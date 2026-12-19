"""The text of a reminder (#577): one message per person, day and channel.

Fixed texts from the message catalogue, with the consultation and a link filled
in. Whoever triggers a send cannot add free text. Every message ends with the
same footer: why the person gets it, that Proto sends it through Protowikibot,
and how to stop it: a link to the person's reminder settings page in Proto
(#576 part b). That link is the same for everyone: it carries no token and names
no consultation, and the page asks for a login. No operator is named.

A talk page is public. A consultation is named on a talk page only when its
``reminder_talk_names_consultation`` setting is on; otherwise the note says "a
Proto consultation" and links to Proto's front page, not to the consultation.
On a talk page the organizer-written title is shown as plain text, never as
wikitext.

One more text is not a reminder: the note for an account that cannot receive
wiki-mail (#579, ``build_not_emailable_note``). It is posted on a public talk
page, so it is the same for everyone: it is built from the settings link alone,
with no consultation, no person and no reminder to take anything from.

An "unanswered items" line (#602) says "more than" the site-wide number, never
how many statements the person has left: the builder is handed that one number
(``MessageSettings.unanswered_threshold``) and nothing about the person.

Every message is in English for now. A message in the consultation's language
would tell anyone reading a public talk page, or the wiki-mail log, which
language community's consultation the person joined, so the language choice
waits for its own decision.
"""

from dataclasses import dataclass
from urllib.parse import quote

import i18n
from services.reminders import REMINDER_TYPES, RESULTS, UNANSWERED, mail_title

BOT_ACCOUNT = 'Protowikibot'
# Where a person writes with a question or request: the one contact link, used in the
# reminder mail footer. Replies to the bot's mail are not read (#623).
CONTACT_URL = 'https://meta.wikimedia.org/wiki/Talk:Proto'
# The signed-in page where a person changes or stops their reminders (#576 part b).
SETTINGS_PATH = '/reminders'
# Every message is in English for now (see above).
_LOCALE = i18n.SOURCE_LOCALE


@dataclass(frozen=True)
class ReminderMessage:
    subject: str     # wiki-mail subject, or the talk-page section title
    body: str        # plain text for wiki-mail; wikitext for a talk page
    summary: str     # edit summary (talk page only)


@dataclass(frozen=True)
class MessageSettings:
    base_url: str          # Proto's public address, e.g. https://wiki-polis.toolforge.org
    # "Unanswered items": the site-wide number the message names ("more than 5").
    # Required, with no default: whoever builds the settings passes the number the
    # batch selects by (the app's REMINDERS_UNANSWERED_THRESHOLD), so the text and
    # the selection cannot differ unnoticed.
    unanswered_threshold: int


# The last round participants take part in; its reminders say so (#681). Reminders
# that leave out the consultation's name leave out the phase too, so they do not.
LAST_ROUND_PHASE = 'informed_voting'


def _one_line(text) -> str:
    """Organizer-written text on one line, so it cannot fake lines of its own."""
    return ' '.join(str(text).split())


def _plain_wikitext(text: str) -> str:
    """Organizer-written text shown literally in wikitext: one line, inside <nowiki>.

    Every '<' becomes '&lt;', so no tag in the title can close the nowiki, in any
    case or spacing. MediaWiki decodes the entity inside nowiki, so readers see '<'.
    """
    return '<nowiki>' + _one_line(text).replace('<', '&lt;') + '</nowiki>'


def _consultations(reminders) -> int:
    return len({r.conversation.id for r in reminders})


def settings_link(settings: MessageSettings) -> str:
    """The stop link: the reminder settings page. No token, no consultation, no person."""
    return f"{settings.base_url.rstrip('/')}{SETTINGS_PATH}"


def _link(settings: MessageSettings, conversation) -> str:
    return f"{settings.base_url.rstrip('/')}/c/{quote(conversation.slug)}"


def _phase(reminder, locale: str) -> str:
    return i18n.resolve(f'phase-label-{reminder.phase_key}', locale)


def _kind(reminder) -> str:
    kind = reminder.reminder_type
    if kind not in REMINDER_TYPES:
        raise ValueError(f'unknown reminder type: {kind}')
    return kind


def _named_item(reminder, settings, locale, *, wikitext: bool = False) -> str:
    """One line that names the consultation and links to it."""
    kind = _kind(reminder)
    conv = reminder.conversation
    # The short title when the organizer gave one, else the full title (#688).
    title = _plain_wikitext(mail_title(conv)) if wikitext else _one_line(mail_title(conv))
    if kind == RESULTS:
        return i18n.resolve('reminder-item-results', locale, (title, _link(settings, conv)))
    if kind == UNANSWERED:
        line = i18n.resolve('reminder-item-unanswered', locale, (
            title, _phase(reminder, locale), _link(settings, conv),
            settings.unanswered_threshold))
    else:
        line = i18n.resolve(f'reminder-item-{kind}', locale,
                            (title, _phase(reminder, locale), _link(settings, conv)))
    if reminder.phase_key == LAST_ROUND_PHASE:
        line = f"{line} {i18n.resolve('reminder-item-last-round', locale)}"
    return line


def _unnamed_item(reminder, settings, locale) -> str:
    """One line that says "a Proto consultation": no title, no phase name, no link.

    The phase name is left out too: with the date and the wiki it could point to one
    consultation. An "unanswered items" line carries the site-wide number only.
    """
    kind = _kind(reminder)
    if kind == UNANSWERED:
        return i18n.resolve('reminder-item-unnamed-unanswered', locale,
                            (settings.unanswered_threshold,))
    return i18n.resolve(f'reminder-item-unnamed-{kind}', locale)


def build_email(reminders, settings: MessageSettings) -> ReminderMessage:
    """One wiki-mail for everything due for one person today."""
    if not reminders:
        raise ValueError('no reminders')
    locale = _LOCALE
    if len(reminders) == 1:
        only = reminders[0]
        subject = i18n.resolve(f'reminder-mail-subject-{only.reminder_type}', locale,
                               (_one_line(mail_title(only.conversation)),))
    else:
        subject = i18n.resolve('reminder-mail-subject-combined', locale, (len(reminders),))
    items = [_named_item(r, settings, locale) for r in reminders]
    footer = i18n.resolve('reminder-mail-footer', locale, (
        _consultations(reminders), CONTACT_URL, settings_link(settings),
    ))
    body = '\n\n'.join(items + ['--', footer])
    return ReminderMessage(subject=subject, body=body, summary='')


def build_talk(reminders, settings: MessageSettings) -> ReminderMessage:
    """One talk-page section for everything due for one person today on one wiki."""
    if not reminders:
        raise ValueError('no reminders')
    locale = _LOCALE
    named = [r.conversation.reminder_talk_names_consultation for r in reminders]
    items = [_named_item(r, settings, locale, wikitext=True) if n else _unnamed_item(r, settings, locale)
             for r, n in zip(reminders, named)]
    if not all(named):
        items.append(i18n.resolve('reminder-talk-see-proto', locale,
                                  (settings.base_url.rstrip('/'),)))
    footer = i18n.resolve('reminder-talk-footer-named' if all(named) else
                          'reminder-talk-footer-unnamed', locale,
                          (_consultations(reminders), settings_link(settings)))
    title = i18n.resolve('reminder-talk-title', locale, (len(reminders),))
    body = '\n\n'.join([f'* {item}' for item in items] + [f"''{footer}''"])
    summary = i18n.resolve('reminder-talk-summary', locale)
    return ReminderMessage(subject=title, body=body, summary=summary)


def build_not_emailable_note(settings: MessageSettings) -> ReminderMessage:
    """The one talk-page note for an account that cannot receive wiki-mail (#579).

    Public, and the same for everyone. It takes no reminder and no person, so it
    cannot name a consultation, whatever the organizer's setting says, and it says
    nothing about what the person did in Proto.
    """
    locale = _LOCALE
    return ReminderMessage(
        subject=i18n.resolve('reminder-note-not-emailable-title', locale),
        body=i18n.resolve('reminder-note-not-emailable-body', locale,
                          (settings_link(settings),)),
        summary=i18n.resolve('reminder-note-not-emailable-summary', locale),
    )
