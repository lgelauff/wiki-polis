"""#631 part a: stored HTML introductions and closing texts become Markdown, once."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from db import db
from services.markdown_text import render_markdown

MIGRATION_PATH = (
    Path(__file__).parents[1] / 'migrations' / 'versions'
    / '9461d309d17e_organizer_texts_as_markdown.py'
)


def _migration():
    spec = spec_from_file_location('organizer_texts_as_markdown', MIGRATION_PATH)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Texts as the old nh3 clean-up stored them.
OLD_TEXTS = [
    '<p>Help shape <strong>the plan</strong> &amp; its <em>budget</em>.</p>',
    'Should you own a cat or a dog? Vote on the statements below.',
    '<p>First line<br>second line</p><p>Second paragraph.</p>',
    '<ul><li>one</li><li>two <a href="https://meta.wikimedia.org/wiki/A B" '
    'title="Say &quot;hi&quot;" rel="noopener noreferrer">link</a></li></ul>',
    '<ol><li><p>x</p></li><li>y<ul><li>z</li></ul></li></ol>',
    '<p>- not a list<br>1. not numbered<br>2) neither; * _ [x] &lt;b&gt; \\ stay text</p>',
    '<p>A <strong> spaced </strong>word.</p>',
    '<p><strong><a href="https://example.org">bold link</a></strong> <a href="/c/test">here</a></p>',
    '<p>no-break\xa0space</p>',
    '<p><a href="http://example.org/a\\">back</a> <a href="http://example.org/a\tb">tab</a></p>',
    '<p><em>a</em><em>b</em></p>',
    '<p><br>edge<br></p>',
]


@pytest.mark.parametrize('html', OLD_TEXTS)
def test_each_converted_text_looks_the_same(html):
    migration = _migration()
    markdown = migration.to_markdown(html)
    assert migration.changes(html) is None
    assert migration.visible(render_markdown(markdown)) == migration.visible(html)


def test_text_that_would_look_different_is_reported():
    migration = _migration()
    markdown, rendered = migration.changes('<p>a<br><br>b</p>')
    assert markdown == 'a\nb'
    assert rendered == '<p>a<br>\nb</p>'


def test_formatting_characters_typed_as_text_are_escaped():
    migration = _migration()
    assert migration.to_markdown('<p>- a * b</p>') == '\\- a \\* b'
    assert migration.to_markdown('<p>3. c</p>') == '3\\. c'
    assert render_markdown(migration.to_markdown('<p>&lt;script&gt;x&lt;/script&gt;</p>')) == (
        '<p>&lt;script&gt;x&lt;/script&gt;</p>'
    )


def _conversations(engine, rows):
    metadata = sa.MetaData()
    table = sa.Table('conversations', metadata,
                     sa.Column('id', sa.Integer, primary_key=True),
                     sa.Column('intro_text', sa.Text, nullable=True),
                     sa.Column('outro_text', sa.Text, nullable=True))
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(table.insert(), rows)
    return table


def _run(engine, step):
    migration = _migration()
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            getattr(migration, step)()


def test_upgrade_stores_markdown_and_downgrade_gives_html_back():
    engine = sa.create_engine('sqlite://')
    table = _conversations(engine, [
        {'id': 1, 'intro_text': OLD_TEXTS[0], 'outro_text': '<p>Thank you.</p>'},
        {'id': 2, 'intro_text': None, 'outro_text': ''},
        {'id': 3, 'intro_text': OLD_TEXTS[3], 'outro_text': None},
    ])

    _run(engine, 'upgrade')
    with engine.connect() as connection:
        rows = {row.id: row for row in connection.execute(sa.select(table))}
    assert rows[1].intro_text == 'Help shape **the plan** \\& its *budget*.'
    assert rows[1].outro_text == 'Thank you.'
    assert rows[2].intro_text is None and rows[2].outro_text == ''
    assert rows[3].intro_text.startswith('- one\n- two [link](')

    _run(engine, 'downgrade')
    migration = _migration()
    with engine.connect() as connection:
        rows = {row.id: row for row in connection.execute(sa.select(table))}
    assert rows[1].intro_text == (
        '<p>Help shape <strong>the plan</strong> &amp; its <em>budget</em>.</p>'
    )
    assert migration.visible(rows[3].intro_text) == migration.visible(OLD_TEXTS[3])
    assert rows[2].intro_text is None and rows[2].outro_text == ''


def test_the_check_command_lists_only_texts_that_would_change(app, conversation):
    conversation.intro_text = '<p>Fine <strong>text</strong>.</p>'
    conversation.outro_text = '<p>a<br><br>b</p>'
    db.session.commit()

    result = app.test_cli_runner().invoke(args=['markdown-check'])

    assert result.exit_code == 0
    assert f'{conversation.slug} (id {conversation.id}), closing text:' in result.output
    assert 'now:      <p>a<br><br>b</p>' in result.output
    assert 'introduction' not in result.output
    assert result.output.rstrip().endswith('1 of 2 texts would look different.')
    db.session.refresh(conversation)
    assert conversation.outro_text == '<p>a<br><br>b</p>'


def test_the_frozen_renderer_matches_the_page_renderer():
    migration = _migration()
    for markdown in [migration.to_markdown(html) for html in OLD_TEXTS] + [
        '<script>x</script> [a](javascript:x) **b** <b>c</b>', '- a\n- b', '[m](mailto:a@b.org)',
    ]:
        assert migration.render(markdown) == render_markdown(markdown), markdown
