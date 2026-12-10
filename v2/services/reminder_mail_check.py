"""The "check again" button for paused wiki-mail (#580).

Wiki-mail is paused for a person after their account could not receive it twice
(#579, services/reminder_mail_state.py). The person sees that on their own reminder
settings page, with a button that asks the wikis again, now.

``check_again`` works on the person it is handed and nobody else; the route hands it
the signed-in caller. It asks only when that person is paused, so it cannot be used to
find out whether some account can receive wiki-mail, and a person who is not paused
costs the wikis nothing. It only reads at the wiki (the same question the sender
asks before a wiki-mail): it posts nothing and mails nothing.

The pause ends only on a wiki's answer that the account can receive wiki-mail. Every
other answer, no answer, an error, or no bot login configured leaves the pause as it is.
Nothing is recorded about the check, and no row is made for a person who has none.
"""

from db import Conversation, Participant, Participation, db
from services import reminder_mail_state, reminder_wikis
from services.reminder_settings import PRACTICE
from services.reminder_test import ClientFactory
from services.wiki_bot import FALLBACK_WIKI, BotCredentials, WikiBotError

NOT_PAUSED = 'not_paused'        # nothing to check: no wiki was asked
RESUMED = 'resumed'              # a wiki says the account can receive wiki-mail: pause ended
STILL_PAUSED = 'still_paused'    # Meta says the account cannot receive wiki-mail
CHECK_FAILED = 'check_failed'    # no usable answer: the pause stays
OUTCOMES = (NOT_PAUSED, RESUMED, STILL_PAUSED, CHECK_FAILED)


def wikis_to_ask(participant: Participant) -> list[str]:
    """The wikis of the consultations this person joined, then Meta: where the sender
    asks before a wiki-mail (the consultation's wiki, then Meta as the fallback)."""
    joined = (
        db.session.query(Conversation.reminder_wiki)
        .join(Participation, Participation.conversation_id == Conversation.id)
        .filter(Participation.participant_id == participant.id,
                Conversation.access_policy != PRACTICE)
        .distinct()
    )
    wikis = sorted(wiki for (wiki,) in joined
                   if reminder_wikis.is_known_wiki(wiki) and wiki != FALLBACK_WIKI)
    return [*wikis, FALLBACK_WIKI]


def check_again(participant: Participant, *, credentials: BotCredentials | None,
                client_factory: ClientFactory) -> str:
    """Ask the wikis whether this person's account can receive wiki-mail, and end
    their pause when one says yes. Returns one of ``OUTCOMES``."""
    if not reminder_mail_state.is_paused(participant.id):
        return NOT_PAUSED
    if credentials is None:
        # No bot login on this server: no wiki is asked, as for every reminder.
        return CHECK_FAILED
    answer = None
    for wiki in wikis_to_ask(participant):
        answer = _ask(client_factory, wiki, credentials, participant.mw_username)
        if answer is True:
            # The one place a pause ends, and only on this answer.
            reminder_mail_state.resume(participant.id)
            return RESUMED
    # No wiki said yes. Meta was asked last, and its answer decides what the person is
    # told, as it decides ``not_emailable`` for the sender: "no" only when Meta's
    # answer is about the account itself.
    return STILL_PAUSED if answer is False else CHECK_FAILED


def _ask(client_factory: ClientFactory, wiki: str, credentials: BotCredentials,
         username: str) -> bool | None:
    """True or False when the wiki answers about the account; None for anything else."""
    try:
        client = client_factory(wiki, credentials)
        try:
            answer = client.mail_status(username)
        finally:
            close = getattr(client, 'close', None)
            if close:
                close()
    except WikiBotError:
        return None
    # Only a plain yes or no counts; anything else a client hands back is no answer.
    return answer if isinstance(answer, bool) else None
