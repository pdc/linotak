from django import forms
from django.contrib import admin
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from ..images.templatetags.image_representations import square_representation
from .models import (
    Locator,
    LocatorImage,
    Note,
    NoteSubject,
    Person,
    Profile,
    Series,
    Tag,
)
from .tag_filter import canonicalize_tag_name


class SeriesAdmin(admin.ModelAdmin):
    list_display = ["name", "title", "created", "modified"]
    raw_id_fields = ["icon", "apple_touch_icon"]


class TagMergeForm(forms.ModelForm):
    confirm_merge = forms.BooleanField(
        required=False,
        label=_("Confirm alias change across all series"),
        help_text=_(
            "Making this tag an alias moves its notes and aliases to the selected "
            "tag in all series. Removing the alias later will not move them back."
        ),
    )

    def clean_name(self):
        return canonicalize_tag_name(self.cleaned_data["name"])

    def clean(self):
        data = super().clean()
        if "alias_of" in self.changed_data and not data.get("confirm_merge"):
            self.add_error("confirm_merge", _("Please confirm the alias change."))
        return data


class TagAdmin(admin.ModelAdmin):
    search_fields = ["name", "label"]
    autocomplete_fields = ["alias_of"]
    list_display = ["label", "alias_of"]

    def has_change_permission(self, request, obj=None):
        if obj and obj.alias_of_id and not request.user.has_perm("notes.merge_tag"):
            return False
        return super().has_change_permission(request, obj)

    def get_form(self, request, obj=None, **kwargs):
        if request.user.has_perm("notes.merge_tag"):
            kwargs["form"] = TagMergeForm
        else:
            kwargs["exclude"] = ["alias_of"]
        return super().get_form(request, obj, **kwargs)


class NoteSubjectInline(admin.TabularInline):
    model = NoteSubject
    extra = 0
    raw_id_fields = ["locator"]


class NoteAdmin(admin.ModelAdmin):
    autocomplete_fields = ["subjects"]
    date_hierarchy = "published"
    filter_horizontal = ["tags"]
    inlines = [
        NoteSubjectInline,
    ]
    list_display = ["__str__", "series", "author", "published"]
    list_filter = [
        "published",
    ]
    search_fields = ["text", "subjects__url", "tags__name"]


def queue_fetch(model_admin, request, queryset):
    """Queue the images to be retrieved."""
    for locator in queryset:
        locator.queue_fetch()


queue_fetch.short_description = "Queue fetch"


def image_thumbnail(locator_image):
    return format_html(
        '<div style="display: inline-block; background-color: #DED">'
        "{representation}</div>",
        representation=square_representation(locator_image.image, 40) or "–",
    )
    return


image_thumbnail.short_description = "Thumbnail"


def image_size(locator_image):
    if not locator_image.image.width or not locator_image.image.height:
        return "–"
    return "%d\u2009×\u2009%d" % (locator_image.image.width, locator_image.image.height)


image_size.short_description = "Image size"


class LocatorImageInline(admin.TabularInline):
    model = LocatorImage
    extra = 0
    raw_id_fields = ["image"]
    readonly_fields = [image_thumbnail, image_size]


class LocatorAdmin(admin.ModelAdmin):
    date_hierarchy = "created"
    search_fields = ["url", "title"]
    actions = [queue_fetch]
    inlines = [
        LocatorImageInline,
    ]
    list_display = ["__str__", "title", "scanned"]
    list_filter = ["scanned"]
    search_fields = ["url", "title", "text"]
    raw_id_fields = ["via"]


class ProfileInline(admin.TabularInline):
    model = Profile
    extra = 0


class PersonAdmin(admin.ModelAdmin):
    list_display = ["__str__", "slug"]
    search_fields = ["native_name", "description", "slug"]
    inlines = [ProfileInline]
    raw_id_fields = ["image"]
    readonly_fields = [image_thumbnail, image_size]


admin.site.register(Series, SeriesAdmin)
admin.site.register(Tag, TagAdmin)
admin.site.register(Note, NoteAdmin)
admin.site.register(Locator, LocatorAdmin)
admin.site.register(Person, PersonAdmin)
