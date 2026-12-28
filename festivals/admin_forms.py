import json
from zoneinfo import ZoneInfo

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from unfold.forms import BaseDialogForm
from unfold.widgets import UnfoldAdminSelectWidget

from applications.forms import NativeDateInput
from applications.schema import (
    export_schema,
    hiding_state,
    prepare_templates,
    schema_revision,
    template_catalog_revision,
    template_editor_data,
)

from .models import Festival, OrganizerTeam
from .services import (
    EDITABLE_FIELDS,
    _schema_update,
    check_metadata_revision,
    festival_action_preview,
    metadata_revision,
)


class FestivalActionDialogForm(BaseDialogForm):
    confirmation = forms.CharField(widget=forms.HiddenInput)
    form_before_template = "admin/festivals/action_dialog_details.html"
    action_name = "archive"

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        self.preview = festival_action_preview(
            object_id, actor=request.user, action=self.action_name
        )
        self.initial["confirmation"] = self.preview["confirmation"]
        self.notice = ""

    def get_before_template_context(self, request, object_id):
        return {
            "preview": self.preview,
            "notice": self.notice,
            "action_name": self.action_name,
        }


class UnpublishDialogForm(FestivalActionDialogForm):
    action_name = "unpublish"


class DeleteFestivalDialogForm(FestivalActionDialogForm):
    action_name = "delete"


class SaveArchiveDialogForm(BaseDialogForm):
    confirmation = forms.CharField(widget=forms.HiddenInput)
    form_before_template = "admin/festivals/action_dialog_details.html"

    def __init__(
        self,
        request,
        object_id=None,
        *args,
        preview=None,
        changes=None,
        notice="",
        blocked=False,
        **kwargs,
    ):
        super().__init__(request, object_id, *args, **kwargs)
        self.preview = preview
        self.changes = changes or {}
        self.notice = notice
        self.blocked = blocked
        if preview:
            self.initial["confirmation"] = preview["confirmation"]

    def get_before_template_context(self, request, object_id):
        return {
            "preview": self.preview,
            "changes": self.changes,
            "notice": self.notice,
            "blocked": self.blocked,
        }


def timezone_choices(current):
    regional = {0: "UTC", 7: "Asia/Krasnoyarsk"}
    # IANA Etc/GMT identifiers use the opposite sign to UTC offsets.
    zones = [regional.get(hour, f"Etc/GMT{-hour:+d}") for hour in range(-12, 15)]
    if current and current not in zones:
        # Preserve existing regional zones, including fractional offsets and DST.
        zones.append(current)
    now = timezone.now()
    choices = []
    for zone in zones:
        offset = now.astimezone(ZoneInfo(zone)).strftime("%z")
        label = f"UTC{offset[:3]}:{offset[3:]}"
        if zone == "Asia/Krasnoyarsk":
            label += " — Красноярск"
        choices.append((zone, label))
    return choices


class FestivalForm(forms.ModelForm):
    metadata_revision = forms.CharField(required=False, widget=forms.HiddenInput)
    templates = forms.JSONField(required=False, widget=forms.HiddenInput)
    templates_revision = forms.CharField(required=False, widget=forms.HiddenInput)
    schema = forms.JSONField(required=False, widget=forms.HiddenInput)
    schema_revision = forms.CharField(required=False, widget=forms.HiddenInput)
    schema_hiding = forms.JSONField(required=False, widget=forms.HiddenInput)
    timezone = forms.ChoiceField(
        label="Часовой пояс",
        help_text="Выберите часовой пояс. По умолчанию — Красноярск (UTC+07:00).",
        widget=UnfoldAdminSelectWidget,
    )

    class Meta:
        model = Festival
        fields = (*EDITABLE_FIELDS, "team")
        widgets = {"start_date": NativeDateInput, "end_date": NativeDateInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .access import selectable_teams

        actor = getattr(self, "schema_actor", None)
        if "team" in self.fields:
            if actor is None:
                self.fields["team"].queryset = OrganizerTeam.objects.none()
            else:
                self.fields["team"].queryset = selectable_teams(actor)
                self.fields["team"].required = True
                if self.instance.pk and not actor.is_superuser:
                    self.fields["team"].disabled = True
                elif not self.instance.pk and not actor.is_superuser:
                    team_ids = list(
                        self.fields["team"].queryset.values_list("pk", flat=True)[:2]
                    )
                    if len(team_ids) == 1:
                        self.initial["team"] = team_ids[0]
                        if self.is_bound and not self.data.get("team"):
                            self.data = self.data.copy()
                            self.data["team"] = str(team_ids[0])
        self.fields["timezone"].choices = timezone_choices(self.instance.timezone)
        self.initial.setdefault("timezone", self.instance.timezone)
        self.initial.setdefault("metadata_revision", metadata_revision(self.instance))
        self.initial.setdefault("templates", template_editor_data(self.instance))
        self.initial.setdefault(
            "templates_revision", template_catalog_revision(self.instance)
        )
        self.initial.setdefault("schema", export_schema(self.instance))
        self.initial.setdefault("schema_revision", schema_revision(self.instance))
        self.initial.setdefault("schema_hiding", hiding_state(self.instance))
        for name in ("start_date", "end_date"):
            if name in self.fields:
                self.fields[name].label += " *"
                self.fields[name].help_text = "Обязательно для публикации."

    def clean(self):
        data = super().clean()
        if self.instance.pk:
            try:
                check_metadata_revision(self.instance, data.get("metadata_revision"))
            except ValidationError as error:
                self.add_error(None, error)
        if self.instance.status != Festival.Status.DRAFT:
            for name in ("start_date", "end_date"):
                if name in data and data[name] is None:
                    self.add_error(name, "Заполните дату опубликованного фестиваля.")
        if data.get("templates") is not None and hasattr(self, "schema_actor"):
            try:
                _, self.visible_templates = prepare_templates(
                    self.instance,
                    data["templates"],
                    data.get("templates_revision"),
                    self.schema_actor,
                )
            except ValidationError as error:
                self.add_error("templates", error)
        elif data.get("schema") is not None and hasattr(self, "schema_actor"):
            try:
                _schema_update(
                    self.instance, self.festival_changes(), self.schema_actor
                )
            except ValidationError as error:
                self.add_error("schema", ValidationError(error.messages))
                self.data = self.data.copy()
                self.data["schema_hiding"] = json.dumps(hiding_state(self.instance))
        return data

    def festival_changes(self):
        changes = {
            name: self.cleaned_data[name]
            for name in EDITABLE_FIELDS
            if name in self.cleaned_data
        }
        if "team" in self.cleaned_data and self.cleaned_data["team"]:
            changes["team_id"] = self.cleaned_data["team"].pk
        if self.instance.pk:
            changes["_metadata_revision"] = self.cleaned_data.get(
                "metadata_revision", ""
            )
        if self.cleaned_data.get("templates") is not None:
            changes.update(
                _templates=self.cleaned_data["templates"],
                _templates_revision=self.cleaned_data["templates_revision"],
            )
        elif self.cleaned_data.get("schema") is not None:
            changes.update(
                _schema=self.cleaned_data["schema"],
                _schema_revision=self.cleaned_data.get("schema_revision", ""),
                _schema_hiding=self.cleaned_data.get("schema_hiding") or {},
            )
        return changes
