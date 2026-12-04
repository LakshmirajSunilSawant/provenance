"""Access control and redaction (CF-10).

Claims inherit the access groups of their source. Any view of a conflict is
built per recipient: a side the recipient cannot read is replaced by a
labelled reference (source type, owner team) with no text, value or title.
"""
from __future__ import annotations

from .models import Claim, Source, User


def can_read(user: User, source: Source) -> bool:
    if user.id in source.owner_ids:
        return True
    return bool(set(user.groups) & set(source.access_groups))


def claim_view(user: User, claim: Claim, source: Source, owners: dict[str, str]) -> dict:
    """A claim as a given user may see it."""
    owner_names = [owners.get(o, o) for o in source.owner_ids]
    if can_read(user, source):
        return {
            "redacted": False,
            "claim_id": claim.id,
            "source_id": source.id,
            "source_title": source.title,
            "source_type": source.type,
            "owner_team": source.owner_team,
            "owners": owner_names,
            "subject": claim.subject,
            "value": claim.value.get("raw", ""),
            "scope": claim.scope,
            "effective_date": claim.effective_date,
            "span": claim.span.text,
            "section": claim.span.section,
            "version_id": claim.version_id,
        }
    return {
        "redacted": True,
        "claim_id": claim.id,
        "source_type": source.type,
        "owner_team": source.owner_team,
        "owners": owner_names,
        "label": f"Restricted {source.sensitivity} {source.type} owned by {source.owner_team}. "
                 f"Request access in the source system.",
    }


def leaked_text(view: dict, hidden_texts: list[str]) -> bool:
    """True if any hidden text appears anywhere in a serialised view."""
    blob = repr(view).lower()
    return any(t and t.lower() in blob for t in hidden_texts)


def access_key(user: User, sources) -> str:
    """Permission fingerprint: users with the same key can read exactly the same sources.

    Retrieval results are cached under this key, so two users with identical
    permissions share work, and nobody is served another permission set's entries.
    """
    import hashlib
    owned = sorted(s.id for s in sources if user.id in s.owner_ids and not set(user.groups) & set(s.access_groups))
    return hashlib.sha1(("|".join(sorted(user.groups)) + "#" + "|".join(owned)).encode()).hexdigest()[:16]


SENSITIVITIES = ("general", "finance", "security", "hr", "legal")


class GrantError(ValueError):
    """A new source asks for owners or audiences its creator may not grant. `status` is the HTTP code."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


def check_grant(user: User, users: dict, owner_ids: list[str], access_groups: list[str], sensitivity: str) -> None:
    """Who a new source's creator may name as owners, and who they may share it with.

    Admins may grant anything. Everyone else may name as owners only themselves and people
    on their own team, and may share only with groups they belong to: otherwise an owner
    could route conflicts into strangers' inboxes or publish to audiences they cannot see.
    The checks apply to the final metadata, including any front matter inside the file.
    """
    unknown = [o for o in owner_ids if o not in users]
    if unknown:
        raise GrantError(422, f"unknown owner ids: {', '.join(unknown)}")
    if not owner_ids:
        raise GrantError(422, "a source needs at least one owner")
    if not access_groups:
        raise GrantError(422, "a source needs at least one access group")
    if sensitivity not in SENSITIVITIES:
        raise GrantError(422, f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
    if "admin" in user.roles:
        return
    foreign = [o for o in owner_ids if o != user.id and not (user.team and users[o].team == user.team)]
    if foreign:
        raise GrantError(403, f"you can only name yourself or people on your team as owners, not {', '.join(foreign)}")
    outside = [g for g in access_groups if g not in user.groups]
    if outside:
        raise GrantError(403, f"you can only share with groups you belong to, not {', '.join(outside)}")
