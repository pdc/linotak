"""Tag aliases belong to the site, even when notes belong to different series."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError, QuerySet
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.timezone import now

from ..forms import NoteForm
from ..models import Note, Tag
from .factories import NoteFactory, SeriesFactory


class TagAliasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.old = Tag.objects.get_tag("StarshipIntrepid")
        cls.preferred = Tag.objects.get_tag("StarTrekIntrepid")
        cls.series = SeriesFactory()

    def test_merges_notes_in_every_series_without_duplicate_links(self):
        first = NoteFactory(series=self.series, tags=["StarshipIntrepid", "tv"])
        second = NoteFactory(tags=["StarshipIntrepid", "StarTrekIntrepid"])

        self.old.alias_of = self.preferred
        self.old.save()

        self.assertCountEqual(
            first.tags.values_list("name", flat=True), ["startrekintrepid", "tv"]
        )
        self.assertEqual(list(second.tags.all()), [self.preferred])
        self.assertEqual(Tag.objects.get_tag("STARSHIPINTREPID"), self.preferred)
        self.assertIn("#StarTrekIntrepid", first.text_with_links())

    def test_new_and_existing_aliases_link_straight_to_the_final_tag(self):
        earlier = Tag.objects.get_tag("Intrepid")
        earlier.alias_of = self.old
        earlier.save()
        self.old.alias_of = self.preferred
        self.old.save()
        later = Tag.objects.get_tag("AnotherName")
        later.alias_of = earlier
        later.save()

        for alias in (earlier, self.old, later):
            alias.refresh_from_db()
            self.assertEqual(alias.alias_of_id, self.preferred.pk)

    def test_prevents_self_references_and_cycles(self):
        self.old.alias_of = self.old
        with self.assertRaises(ValidationError):
            self.old.save()
        self.old.alias_of = self.preferred
        self.old.save()
        self.preferred.alias_of = self.old
        with self.assertRaises(ValidationError):
            self.preferred.save()
        self.preferred.refresh_from_db()
        self.assertIsNone(self.preferred.alias_of_id)
        with self.assertRaises(ProtectedError):
            self.preferred.delete()

    def test_note_form_resolves_an_alias_on_its_own(self):
        self.old.alias_of = self.preferred
        self.old.save()
        author = self.series.editors.get()
        form = NoteForm(
            author.login,
            initial={"series": self.series},
            data={
                "series": self.series.pk,
                "author": author.pk,
                "text": "A ship #STARSHIPINTREPID",
            },
        )
        self.assertTrue(form.is_valid(), form.errors)
        note = form.save()
        self.assertEqual(list(note.tags.all()), [self.preferred])
        self.assertEqual(note.text_with_links(), "A ship\n\n#StarTrekIntrepid")

    def test_extracting_and_removing_an_alias_does_not_delete_shared_tags(self):
        self.old.alias_of = self.preferred
        self.old.save()
        other = NoteFactory(series=self.series, tags=["StarTrekIntrepid"])
        note = NoteFactory(
            series=self.series, text="Hi #StarshipIntrepid #StarTrekIntrepid"
        )
        note.extract_subject()
        self.assertEqual(list(note.tags.all()), [self.preferred])

        note.text = "Changed #new"
        note.extract_subject()
        self.assertEqual(list(other.tags.all()), [self.preferred])
        self.assertEqual(Tag.objects.get_tag("StarshipIntrepid"), self.preferred)
        note.text = "No tags left"
        note.extract_subject()
        self.assertFalse(note.tags.exists())

    def test_failed_merge_rolls_back_tags_and_links(self):
        note = NoteFactory(
            series=self.series, tags=["StarshipIntrepid", "StarTrekIntrepid"]
        )
        update = QuerySet.update

        def fail_on_links(queryset, **changes):
            if queryset.model is Note.tags.through:
                raise RuntimeError("aborted merge")
            return update(queryset, **changes)

        self.old.alias_of = self.preferred
        with patch.object(QuerySet, "update", fail_on_links), self.assertRaises(
            RuntimeError
        ):
            self.old.save()
        self.old.refresh_from_db()
        self.assertIsNone(self.old.alias_of_id)
        self.assertCountEqual(note.tags.all(), [self.old, self.preferred])

    @override_settings(NOTES_DOMAIN="example.com", ALLOWED_HOSTS=[".example.com"])
    def test_old_filter_urls_include_and_exclude_the_canonical_tag(self):
        note = NoteFactory(
            series=self.series, published=now(), tags=["StarshipIntrepid"]
        )
        other = NoteFactory(series=self.series, published=now())
        self.old.alias_of = self.preferred
        self.old.save()

        for tags, expected in [
            ("starshipintrepid", note),
            ("-starshipintrepid", other),
        ]:
            response = self.client.get(
                f"/tagged/{tags}/", HTTP_HOST=f"{self.series.name}.example.com"
            )
            self.assertEqual(list(response.context["object_list"]), [expected])

        feed = self.client.get(
            "/tagged/starshipintrepid/atom/",
            HTTP_HOST=f"{self.series.name}.example.com",
        )
        self.assertContains(feed, note.text)
        self.assertNotContains(feed, other.text)


class TagAliasAdminTests(TestCase):
    def setUp(self):
        self.old = Tag.objects.get_tag("Old")
        self.preferred = Tag.objects.get_tag("Preferred")
        self.url = reverse("admin:notes_tag_change", args=[self.old.pk])
        self.user = get_user_model().objects.create_user(
            username="staff", is_staff=True
        )
        self.user.user_permissions.add(Permission.objects.get(codename="change_tag"))
        self.client.force_login(self.user)
        self.data = {
            "name": self.old.name,
            "label": self.old.label,
            "alias_of": self.preferred.pk,
            "created_0": "2026-01-01",
            "created_1": "12:00:00",
        }

    def test_change_permission_alone_cannot_merge_tags(self):
        self.assertNotContains(self.client.get(self.url), 'name="alias_of"')
        self.client.post(self.url, {**self.data, "confirm_merge": "on"})
        self.old.refresh_from_db()
        self.assertIsNone(self.old.alias_of_id)

    def test_change_permission_alone_cannot_rename_an_alias(self):
        self.old.alias_of = self.preferred
        self.old.save()
        response = self.client.post(self.url, {**self.data, "name": "other"})
        self.assertEqual(response.status_code, 403)
        self.old.refresh_from_db()
        self.assertEqual(self.old.name, "old")

    def test_merge_requires_explicit_confirmation(self):
        self.user.user_permissions.add(Permission.objects.get(codename="merge_tag"))
        response = self.client.post(self.url, self.data)
        self.assertContains(response, "all series")
        self.assertIn("confirm_merge", response.context["adminform"].form.errors)
        self.old.refresh_from_db()
        self.assertIsNone(self.old.alias_of_id)

        response = self.client.post(self.url, {**self.data, "confirm_merge": "on"})
        self.assertEqual(response.status_code, 302)
        self.old.refresh_from_db()
        self.assertEqual(self.old.alias_of_id, self.preferred.pk)

    def test_confirming_a_cycle_returns_a_form_error(self):
        self.user.user_permissions.add(Permission.objects.get(codename="merge_tag"))
        self.preferred.alias_of = self.old
        self.preferred.save()
        response = self.client.post(self.url, {**self.data, "confirm_merge": "on"})
        self.assertIn("alias_of", response.context["adminform"].form.errors)
        self.old.refresh_from_db()
        self.assertIsNone(self.old.alias_of_id)

    def test_adding_a_new_alias_uses_the_same_case_rules_as_hashtags(self):
        self.user.user_permissions.add(
            Permission.objects.get(codename="add_tag"),
            Permission.objects.get(codename="merge_tag"),
        )
        response = self.client.post(
            reverse("admin:notes_tag_add"),
            {
                **self.data,
                "name": "SpareName",
                "label": "Spare Name",
                "confirm_merge": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Tag.objects.get_tag("spareName"), self.preferred)
