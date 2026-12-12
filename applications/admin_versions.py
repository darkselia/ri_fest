from django.core import signing

ANSWER_VERSION_SALT = "applications.admin"


def read_financial_answer_version(request, application, *, json_request):
    token = request.POST.get("answers_version") if json_request else None
    if not token:
        return None
    answers = signing.loads(token, salt=ANSWER_VERSION_SALT, max_age=3600)
    if not isinstance(answers, dict):
        raise signing.BadSignature
    if (
        any(
            key not in answers or answers[key] != expected
            for key, expected in {
                "actor": request.user.pk,
                "application": application.pk,
                "festival": application.festival_id,
                "owner": application.owner_id,
            }.items()
        )
        or not isinstance(answers.get("updated_at"), str)
        or not answers["updated_at"]
        or not isinstance(answers.get("revision"), str)
        or not answers["revision"]
    ):
        raise signing.BadSignature
    return answers


def advance_financial_answer_version(answers, change, *, replayed=False):
    if not answers:
        return None, False
    if replayed or answers["updated_at"] != change.previous_updated_at.isoformat():
        return None, True
    renewed = {**answers, "updated_at": change.application.updated_at.isoformat()}
    return signing.dumps(renewed, salt=ANSWER_VERSION_SALT), False
