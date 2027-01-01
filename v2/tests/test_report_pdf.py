"""A PDF belongs to exactly one stored public version (#766)."""

from datetime import datetime
from importlib import import_module
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import g
import pytest
import sqlalchemy as sa

from db import (ACCOUNT_KIND_VOUCHER, AdminRole, Conversation, Participant, Participation,
                PublishedReport, PublishedReportPDF, db)
from services import report_pdf
from tests.conftest import login
from tests.test_published_report_stored import LATER, REGENERATE, RESULTS, _polis, _publish, _report


def _enable(app, mode='inline'):
    app.config.update(REPORT_PDF_MODE=mode, OAUTH_REDIRECT_URI='https://proto.example/oauth-callback')


def _let_retry():
    """As if the last attempts were long ago."""
    PublishedReport.query.update({'pdf_last_attempt_at': datetime(2026, 1, 1)})
    db.session.commit()


def _url(version):
    return f'{RESULTS}/versions/{version.id}/pdf'


def test_openapi_declares_optional_pdf_and_binary_attachment(client):
    spec = client.get('/api/v1/openapi.json').get_json()
    route = spec['paths']['/conversations/{slug}/results/versions/{versionId}/pdf']['get']
    content = route['responses']['200']['content']
    assert content == {'application/pdf': {'schema': {'type': 'string', 'format': 'binary'}}}
    links = spec['components']['schemas']['ResultsLinks']
    assert 'pdf' not in links['required'] and links['properties']['pdf']['type'] == 'string'


def test_disabled_and_unknown_mode_never_generate_or_serve(app, admin_client, conversation):
    with patch('services.report_pdf.render') as render:
        _publish(admin_client, conversation)
        assert not render.called
        version = PublishedReport.query.one()
        db.session.add(PublishedReportPDF(report_id=version.id, content=b'stored'))
        db.session.commit()
        for mode in ('off', 'typo'):
            _enable(app, mode)
            assert 'pdf' not in _report(admin_client)['links']
            assert admin_client.get(_url(version)).status_code == 404
            assert app.test_cli_runner().invoke(args=['render-report-pdfs']).exit_code != 0
        assert not render.called


def test_publication_and_regeneration_keep_distinct_anonymous_files(
    app, admin_client, conversation, participant,
):
    _enable(app)
    with patch('services.report_pdf.render', side_effect=[b'first', b'second']) as render:
        _publish(admin_client, conversation)
        first = PublishedReport.query.one()
        assert _report(admin_client)['links']['pdf'] == _url(first)
        with _polis(LATER):
            assert admin_client.post(REGENERATE).status_code == 200
        second = PublishedReport.query.order_by(PublishedReport.id.desc()).first()
        assert _report(admin_client)['links']['pdf'] == _url(second)
        for version, call in zip((first, second), render.call_args_list, strict=True):
            copy = call.args[0]
            assert copy['statements'] == version.public_payload['statements']
            assert copy['statements'] != version.full_payload['statements']
            assert not any(copy['viewer'].values())
            assert ('regeneratedAt' in copy) == (version == second)
            assert call.kwargs['online'] == (
                f'https://proto.example/c/test-conv/report?version={version.id}&anon=1')
        db.session.add(Participation(participant_id=participant.id, conversation_id=conversation.id,
                                     pseudonym='private name'))
        other = Conversation(slug='unrelated', polis_id='other123', title='Other', active=False,
                             closed_at=conversation.closed_at)
        db.session.add(other)
        db.session.flush()
        voucher = Participant(account_kind=ACCOUNT_KIND_VOUCHER, conversation_id=other.id, xid='v' * 64)
        db.session.add(voucher)
        db.session.commit()
        code = app.test_client()
        with code.session_transaction() as session:
            session['xid'] = voucher.xid
        joined = app.test_client()
        login(joined, 'testuser')
        public = app.test_client()
        for reader in (public, joined, code, admin_client):
            g.pop('participant', None)
            assert reader.get(_url(second)).data == b'second'
            version = reader.get(f'{RESULTS}/versions/{first.id}').get_json()['data']
            assert version['links']['pdf'] == _url(first)
            response = reader.get(_url(first))
            assert response.data == b'first'
            assert response.mimetype == 'application/pdf'
            assert 'attachment' in response.headers['Content-Disposition']
            assert f'{first.built_at:%Y-%m-%d}-v{first.id}.pdf' in response.headers['Content-Disposition']
            assert 'no-store' in response.headers['Cache-Control']
        db.session.add(AdminRole(participant_id=participant.id, conversation_id=conversation.id,
                                 role='organizer'))
        db.session.commit()
        g.pop('participant', None)
        assert joined.get(_url(first)).data == b'first'
        assert joined.get(_url(first).replace('test-conv', 'unrelated')).status_code == 404
        assert render.call_count == 2


def test_failed_render_leaves_a_retryable_version_without_unpublishing_it(
    app, admin_client, conversation,
):
    _enable(app)
    with patch('services.report_pdf.render', side_effect=RuntimeError('missing renderer')):
        _publish(admin_client, conversation)
        with _polis(LATER):
            assert admin_client.post(REGENERATE).status_code == 200
        first, second = PublishedReport.query.order_by(PublishedReport.id).all()
        assert _report(admin_client)['frozen']
        assert 'pdf' not in _report(admin_client)['links']
        assert admin_client.get(_url(second)).status_code == 404
        assert app.test_cli_runner().invoke(args=['render-report-pdfs']).exit_code != 0
    with patch('services.report_pdf.render', return_value=b'recovered') as render:
        runner = app.test_cli_runner()
        for _ in range(2):
            assert runner.invoke(args=['render-report-pdfs', '--version', str(first.id)]).exit_code == 0
        assert render.call_count == 1
        assert admin_client.get(_url(first)).data == b'recovered'
        assert admin_client.get(_url(second)).status_code == 404
        assert PublishedReport.query.count() == 2


def test_failed_batch_yields_to_unattempted_versions(app, admin_client, conversation):
    _enable(app, 'job')
    _publish(admin_client, conversation)
    with _polis(LATER):
        assert admin_client.post(REGENERATE).status_code == 200
    first, second = PublishedReport.query.order_by(PublishedReport.id).all()
    runner = app.test_cli_runner()
    with patch('services.report_pdf.render', side_effect=[RuntimeError(), b'new', b'retry']):
        args = ['render-report-pdfs', '--limit', '1']
        assert runner.invoke(args=args).exit_code != 0
        assert runner.invoke(args=args).exit_code == 0
        assert PublishedReportPDF.query.one().report_id == second.id
        # Not again in every run: the failed one waits.
        assert '0 PDF(s) stored' in runner.invoke(args=args).output
        _let_retry()
        assert runner.invoke(args=args).exit_code == 0
        assert db.session.get(PublishedReportPDF, first.id).content == b'retry'


def test_job_and_download_respect_closure_and_both_cohort_checks(app, admin_client, conversation):
    _enable(app, 'job')
    public = app.test_client()
    with patch('services.report_pdf.render', return_value=b'job') as render:
        _publish(admin_client, conversation)
        version = PublishedReport.query.one()
        url = _url(version)
        assert public.get(url).status_code == 404 and not render.called
        conversation.report_filter_snapshot = {'explore_filter': {'excluded_pids': [1]}}
        db.session.commit()
        runner = app.test_cli_runner()
        assert runner.invoke(args=['render-report-pdfs']).exit_code != 0 and not render.called
        assert public.get(url).status_code == 503
        conversation.report_filter_snapshot = {}
        db.session.commit()
        _let_retry()
        assert runner.invoke(args=['render-report-pdfs']).exit_code == 0
        assert public.get(url).data == b'job'
        version.full_payload = {**version.full_payload, 'moderation': {'excludedParticipants': 2}}
        db.session.commit()
        assert public.get(url).status_code == 503
        conversation.closed_at = None
        db.session.commit()
        assert public.get(url).status_code == admin_client.get(url).status_code == 404


def test_overlapping_run_leaves_a_started_version_alone(app, admin_client, conversation):
    _enable(app, 'job')
    _publish(admin_client, conversation)
    with _polis(LATER):
        assert admin_client.post(REGENERATE).status_code == 200
    first, second = [row.id for row in PublishedReport.query.order_by(PublishedReport.id)]
    others, rendered = [], []

    def render(report, *, online, **_):
        rendered.append(online)
        if len(rendered) == 1:      # a second run starts while the first one renders
            others.append(app.test_cli_runner().invoke(args=['render-report-pdfs']))
        return b'pdf'

    with patch('services.report_pdf.render', side_effect=render):
        result = app.test_cli_runner().invoke(args=['render-report-pdfs'])
    assert result.exit_code == others[0].exit_code == 0
    assert '1 PDF(s) stored' in result.output and '1 PDF(s) stored' in others[0].output
    assert [f'version={first}&' in rendered[0], f'version={second}&' in rendered[1]] == [True, True]
    assert len(rendered) == 2


def test_withdrawn_versions_and_maintenance_make_no_pdf(app, admin_client, conversation, monkeypatch):
    _enable(app, 'job')
    _publish(admin_client, conversation)
    with _polis(LATER):
        assert admin_client.post(REGENERATE).status_code == 200
    first, second = PublishedReport.query.order_by(PublishedReport.id).all()
    assert admin_client.post(f'{RESULTS}/versions/{first.id}/withdrawal').status_code == 200
    runner = app.test_cli_runner()
    with patch('services.report_pdf.render', return_value=b'pdf') as render:
        monkeypatch.setattr('maintenance.is_on', lambda: True)
        assert runner.invoke(args=['render-report-pdfs']).exit_code == 0 and not render.called
        monkeypatch.setattr('maintenance.is_on', lambda: False)
        assert runner.invoke(args=['render-report-pdfs']).exit_code == 0
        assert runner.invoke(args=['render-report-pdfs', '--version', str(first.id)]).exit_code == 0
    assert [pdf.report_id for pdf in PublishedReportPDF.query] == [second.id]


def test_renderer_gets_the_job_image_libraries_and_nothing_else(
        app, admin_client, conversation, tmp_path, monkeypatch):
    _publish(admin_client, conversation)
    python = tmp_path / 'python'
    python.write_text('#!/bin/sh\necho %PDF-\nenv\necho %%EOF\n')
    python.chmod(0o755)
    monkeypatch.setenv('LD_LIBRARY_PATH', '/layers/lib')
    monkeypatch.setenv('FONTCONFIG_FILE', '/fonts.conf')
    monkeypatch.setenv('SECRET_KEY', 'never-pass-this')
    _enable(app, 'job')
    app.config['REPORT_PDF_PYTHON'] = str(python)
    assert app.test_cli_runner().invoke(args=['render-report-pdfs']).exit_code == 0
    pdf = PublishedReportPDF.query.one().content
    assert b'LD_LIBRARY_PATH=/layers/lib' in pdf and b'FONTCONFIG_FILE=/fonts.conf' in pdf
    assert b'never-pass-this' not in pdf


def test_job_image_and_script(tmp_path):
    """The image has the renderer's pins, and the script the web service's packages."""
    v2 = Path(__file__).resolve().parents[1]
    image = v2 / 'ops/report-pdf-image'
    assert (image / 'requirements.txt').read_text() == (v2 / 'requirements-report-pdf.txt').read_text()

    checkout, packages = tmp_path / 'wiki-polis', tmp_path / 'www/python/venv/lib/python3.13/site-packages'
    checkout.mkdir()
    (checkout / 'v2').symlink_to(v2)
    python = tmp_path / 'bin/python3'
    python.parent.mkdir()
    python.write_text('#!/bin/sh\n[ "$1" = -c ] && echo 3.13 || echo "$PYTHONPATH|$FONTCONFIG_FILE|$*"\n')
    python.chmod(0o755)

    def run():
        return subprocess.run(['bash', str(v2 / 'bin/render-report-pdfs.sh')], text=True, capture_output=True,
                              env={'TOOL_DATA_DIR': str(tmp_path), 'PATH': f'{python.parent}:{os.environ["PATH"]}'})
    assert run().returncode == 1
    packages.mkdir(parents=True)
    used, fonts, command = run().stdout.strip().split('|')
    assert (used, command) == (str(packages), '-m flask --app app render-report-pdfs')
    assert Path(fonts).is_file()


def test_renderer_refuses_personal_or_staff_snapshots_before_spawning(admin_client, conversation):
    _publish(admin_client, conversation)
    row = PublishedReport.query.one()
    public = row.public_payload
    with patch('services.report_pdf.subprocess.run') as child:
        for report in (row.full_payload, {**public, 'viewer': {'pseudonym': 'private'}},
                       {**public, 'statements': [{'viewerSubmitted': True}]},
                       {**public, 'statements': [{'personalDelta': ['agree', 'pass']}]}):
            with pytest.raises(ValueError):
                report_pdf.render(report, built_at='', online='', locale='en', catalogue={},
                                  python='python', node='node')
        assert not child.called


@pytest.mark.skipif(not os.environ.get('REPORT_PDF_TEST_PYTHON'), reason='optional offline renderer')
def test_real_renderer(app, admin_client, conversation):
    _enable(app)
    # Even a link on the renderer's own synthetic origin has no browser router.
    app.config['OAUTH_REDIRECT_URI'] = 'https://example.invalid/oauth-callback'
    app.config['REPORT_PDF_PYTHON'] = os.environ['REPORT_PDF_TEST_PYTHON']
    conversation.title = 'Café <img src="https://example.invalid/x"> Καλημέρα'
    _publish(admin_client, conversation)
    first = PublishedReport.query.one()
    pdf = admin_client.get(_url(first)).data
    assert pdf.startswith(b'%PDF-') and pdf.endswith(b'%%EOF\n')
    with _polis(LATER):
        assert admin_client.post(REGENERATE).status_code == 200
    files = PublishedReportPDF.query.order_by(PublishedReportPDF.report_id).all()
    assert len(files) == 2 and files[0].content == pdf != files[1].content


def test_pdf_migration_is_additive_and_cascades():
    migration = import_module('migrations.versions.b84afc5812ad_published_report_pdfs')
    with sa.create_engine('sqlite://').begin() as conn:
        conn.exec_driver_sql('PRAGMA foreign_keys=ON')
        conn.exec_driver_sql('CREATE TABLE published_reports (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('INSERT INTO published_reports VALUES (1), (2)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            ordering = import_module('migrations.versions.dfc92a465b81_pdf_attempt_order')
            ordering.upgrade()
            assert conn.exec_driver_sql('SELECT pdf_last_attempt_at FROM published_reports').all() == [(None,), (None,)]
            conn.exec_driver_sql("INSERT INTO published_report_pdfs VALUES (1, X'25504446')")
            conn.exec_driver_sql('DELETE FROM published_reports WHERE id=1')
            assert conn.exec_driver_sql('SELECT count(*) FROM published_report_pdfs').scalar() == 0
            ordering.downgrade()
            migration.downgrade()
            assert conn.exec_driver_sql('SELECT id FROM published_reports').scalar() == 2


@pytest.mark.skipif(not os.environ.get('REPORT_PDF_TEST_PYTHON'), reason='optional offline renderer')
def test_multi_page_highlights_keep_captions_attached_to_their_tagged_tables(
        app, admin_client, conversation):
    """A caption previously broke onto a page without its table and aborted tagging."""
    _publish(admin_client, conversation)
    version = PublishedReport.query.one()
    report = version.public_payload
    rows = report['statements']
    prompts = [
        'Opening the café and computer room on Wednesdays would help people who cannot get '
        'to a library on the weekend.',
        'Library branches should extend their Sunday hours by opening the reading room to '
        'everyone before the main book collections open.',
    ]
    version.public_payload = {
        **report, 'title': 'Public library opening hours (synthetic example)',
        'statements': [{**rows[i % 2], 'number': i, 'statementId': i,
                        'statement': f'{prompts[i % 2]} (Example {i + 1})'} for i in range(32)],
    }
    db.session.commit()
    _enable(app, 'job')
    app.config['REPORT_PDF_PYTHON'] = os.environ['REPORT_PDF_TEST_PYTHON']
    result = app.test_cli_runner().invoke(args=['render-report-pdfs'])
    assert result.exit_code == 0, result.output
    assert admin_client.get(_url(version)).data.startswith(b'%PDF-')
