import csv
import datetime
import gzip
import json
import numpy
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from django.core.files.uploadedfile import SimpleUploadedFile
from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from unittest import skipUnless
from django.db import connection
from django.test import SimpleTestCase, TestCase, Client
from .models import Chunk, IssueNote, Persona, ReviewRun, SavedPolicy, Source
from .management.commands.load_sources import PROBE, saved_vectors
from .management.commands.eval_retrieval import hit_at_5, recall_at_5
from .agents.memory.context import assigned_claim, numbered_steps
from .agents.planning import next_phase, next_stage
from .agents.progress import compare_items, evidence, plain_text
from .agents.schemas import BASELINE_ITEMS, report
from .agents.runner import MAX_TOOL_ROUNDS, for_model
from .agents.tools.documents import align_citations, check_quote, flagged_lines
from . import background
from .agents.tools import embedding
from .agents.tools.chunks import CHUNK_CHARS, fill_missing, replace_chunks, split, youth_related
from .agents.tools.sources import compact, other_edition, related
from .agents.validation import align_phrases, keep_found_clauses, validate_moderator, validate_report
from .integrations import transport
from .integrations.policy_suggest import briefing_text, newest_youth_policies

TEXT = '임차인은 월세를 지원받는다. 임대인은 임대차 신고에 협조한다. 지자체는 지원 대상을 따로 정할 수 있다.'
CITATION = {'page': 1, 'quote': '임차인은 월세를 지원받는다.'}


def role(name, basis='explicit'):
    return {'name': name, 'basis': basis, 'doc_role': '문서상 위치', 'gains': '얻는 것', 'burdens': '지는 부담',
            'goal': '지키려는 것', 'red_line': '양보하기 어려운 것',
            'impact': '정책의 의미', 'why_distinct': '이해가 다름', 'citation': CITATION,
            'persona': {'age_group': '20대 후반', 'sex': '여자', 'occupation': '편의점 판매원', 'education': '고등학교', 'marital_status': '미혼',
                        'profile': f'{name} 쪽에서 일하며 혼자 사는 사람이다.', 'value': '매달 나가는 돈을 미리 아는 것'},
            'questions': ['지금 월세로 살고 있나요?', '다른 주거 지원을 받고 있나요?', '언제까지 서류를 낼 수 있나요?']}


ANALYSIS = {'document_type': '지원 공고', 'policy_field': '청년 주거', 'purpose': '월세 지원', 'applies_to': '청년',
            'summary': '월세 지원 정책', 'status': 'ok', 'selection_note': '수혜자·부담자·집행자',
            'other_stakeholders': [], 'roles': [role('임차인'), role('임대인', 'implied'), role('지자체')]}
TWO_ROLES = dict(ANALYSIS, roles=ANALYSIS['roles'][:2])
ISSUE = {'issue': '지원 대상 기준', 'signal': '재량 집중', 'priority': '높음', 'reason': '결정권 집중', 'contested': '입장 차이 내용', 'question': '기준은 무엇인가?', 'low_relevance': [], 'search_terms': ['기초연구사업'], 'clause_id': 'c1'}
CLAUSES = [{'id': 'c1', 'page': 1, 'quote': '임차인은 월세를 지원받는다.', 'loses': '임차인이 지원에서 빠질 수 있다.'}]  # The issues step's scan.


def positions(count):
    return [{'role': index, 'stance': f'역할 {index}의 한 줄 입장'} for index in range(count)]


ITEMS = {
    'issues': {**ISSUE, 'positions': positions(3)},
    'debate': {'issue': '지원 대상 기준', 'claim_summary': '상대 주장 요약', 'response': '반박', 'stake': '지원 대상에서 빠지지 않는 것', 'reason': '상대 주장 요약과 사정', 'request': '기준 공개 요청', 'condition': '기준 공개 시 수용'},
    'final': {'issue': '지원 대상 기준', 'signal': '재량 집중', 'priority': '높음', 'reason': '결정 전 확인 필요', 'impact': '지원에서 빠질 수 있다', 'phrase': '월세를 지원받는다', 'my_reading': '기준이 없으면 탈락할 수 있다고 읽는다', 'other_role': '지자체', 'other_reading': '지자체는 재량으로 대상을 정할 수 있다고 읽는다', 'check': '공고문 확인', 'question': '기준은 언제 공개되나?', 'uncertainty': '세부 기준이 문서에 없다'},
}


# A developer's .env may turn the dummy mode on; tests run on the real code paths unless they turn it on themselves.
DUMMY_OFF = patch.dict('os.environ', {'POLICYLENS_DUMMY': '0'})


def setUpModule():
    DUMMY_OFF.start()


def tearDownModule():
    DUMMY_OFF.stop()


def response(data):
    return {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(data)}]}]}


def data_of(payload):
    # A call with tools sends the conversation; its first message is the step input.
    body = payload['input']
    return json.loads(body[0]['content'] if isinstance(body, list) else body)


def stage_of(payload):
    top = payload['text']['format']['schema']['properties']
    if 'speaker' in top:
        return 'moderator'
    fields = top['items']['items']['properties']
    if 'quote' in fields:
        return 'baseline'
    return 'issues' if 'excluded' in top else 'debate' if 'response' in fields else 'final'


def moderation(data, statements=3):
    # A fake moderator: the roles take turns after whoever spoke last, and it closes the issue after a set number of statements.
    said = sum(1 for step in data['history'] if step['stage'] == 'debate' and step['moderator']['next'][0]['issue_id'] == data['current_issue_id'])
    if said >= statements:
        return {'summary': '새 의견이 없어요', 'close': True, 'speaker': -1, 'question': '같은 주장이 되풀이되어 닫아요.', 'shifted_by': 'none'}
    low = next(issue for issue in data['issues'] if issue['id'] == data['current_issue_id']).get('low_relevance', [])
    count = len(data['roles'])
    speaker = next(role % count for role in range(data['last_speaker'] + 1, data['last_speaker'] + count) if role % count not in low)
    return {'summary': '진행 중', 'close': False, 'speaker': speaker, 'question': '앞 발언에 답해 주세요.', 'shifted_by': 'none'}


def result_for(payload, issues=1):
    stage = stage_of(payload)
    data = data_of(payload)
    if stage == 'moderator':
        return moderation(data)
    if stage == 'baseline':
        return {'items': [baseline_item('단일 답변')]}
    item = {**ITEMS[stage], 'citation': CITATION}
    if stage == 'final':
        item['other_role'] = payload['text']['format']['schema']['properties']['items']['items']['properties']['other_role']['enum'][-1]
    if stage != 'issues':
        item['target_ids'] = data['allowed_target_ids']
        fields = payload['text']['format']['schema']['properties']['items']['items']['properties']
        if 'evidence' in fields:  # Cite the first evidence the server gave.
            item['evidence'] = [{'id': fields['evidence']['items']['properties']['id']['enum'][0], 'finding': '자료에서 확인한 내용'}]
        return {'summary': '검토 완료', 'items': [item]}
    items = [{**item, 'issue': item['issue'] if n == 1 else f'다른 쟁점 {n}', 'positions': positions(len(data['roles']))} for n in range(1, issues + 1)]
    return {'summary': '검토 완료', 'items': items, 'clauses': CLAUSES, 'excluded': ['시행일은 자명해 제외했다.']}


def baseline_item(issue):
    # A single-prompt answer item: the same caution fields as the final step, every one filled.
    return {'issue': issue, 'reason': '답변의 이유', 'page': 1, 'quote': '임차인은 월세를 지원받는다.', 'impact': '답변의 영향',
            'phrase': '월세', 'my_reading': '내 해석 문장', 'other_role': '지자체', 'other_reading': '상대 해석 문장', 'check': '확인할 것 문장',
            'question': '물어볼 질문 문장', 'uncertainty': '불확실한 부분 문장'}


def two_issues(payload, key):
    return response(result_for(payload, issues=2))


def report_response(payload, key):
    return response(result_for(payload))


class EmbeddingTests(SimpleTestCase):
    def test_encode_is_normalized_and_semantic(self):
        vectors = embedding.encode(['청년 월세 지원 자격', '월세를 지원받는 청년의 조건', '농업기계 임대 사업 안내', '청년 월세 지원 자격'])
        self.assertEqual(vectors.shape, (4, 768))
        self.assertTrue(numpy.allclose(numpy.linalg.norm(vectors, axis=1), 1, atol=1e-4))
        self.assertTrue(numpy.allclose(vectors[0], vectors[3], atol=1e-5))
        self.assertGreater(vectors[0] @ vectors[1], vectors[0] @ vectors[2] + 0.1)


class ChunkTests(SimpleTestCase):
    def test_split_numbers_pages_and_caps_length(self):
        pages = ['짧다', '가' * 60 + '\n\n' + '나' * (CHUNK_CHARS + 50)]
        parts = split(pages)
        self.assertEqual({page for page, _ in parts}, {2})
        self.assertTrue(all(len(text) <= CHUNK_CHARS for _, text in parts))
        self.assertEqual(''.join(text for _, text in parts).replace('\n', ''), '가' * 60 + '나' * (CHUNK_CHARS + 50))

    def test_split_packs_short_paragraphs_together(self):
        self.assertEqual(split(['첫 문단 ' * 6 + '\n\n' + '둘째 문단 ' * 6]), [(1, '첫 문단 ' * 6 + '\n\n' + '둘째 문단 ' * 6)])

    def test_youth_related_news(self):
        self.assertTrue(youth_related('청년 월세 지원 확대', ['본문']))
        self.assertFalse(youth_related('단감 수출 증가', ['농가 소득이 늘었다']))


class RetrievalEvalTests(SimpleTestCase):
    def test_hit_at_5(self):
        self.assertEqual((hit_at_5(['a', 'b'], ['b']), hit_at_5(['a'], ['c']), hit_at_5([], ['c'])), (1, 0, 0))

    def test_recall_at_5(self):
        self.assertEqual(recall_at_5(['a', 'b', 'x'], ['a', 'b', 'c', 'd']), 0.5)


class PhraseTests(SimpleTestCase):
    def check(self, phrase):
        result = {'items': [{'phrase': phrase, 'citation': {'quote': '임차인은 월세를 지원받는다.'}}]}
        align_phrases(result)
        return result['items'][0]['phrase']

    def test_quoted_phrase_is_kept_as_written(self):
        self.assertEqual(self.check('월세를  지원받는다'), '월세를  지원받는다')

    def test_phrase_sharing_nothing_with_the_quote_is_dropped(self):
        self.assertEqual(self.check('노동시장 취약계층'), '')

    def test_phrase_sharing_only_a_fragment_is_dropped(self):
        # Three shared characters out of a seven-character phrase would show a meaningless scrap as the disputed words.
        self.assertEqual(self.check('임차인이 받는 돈'), '')

    def test_background_logs_reach_the_container_log(self):
        import logging
        self.assertTrue(logging.getLogger('server.background').isEnabledFor(logging.INFO))



class ClauseScanTests(SimpleTestCase):
    def test_flagged_lines_join_the_lines_around_a_split_sentence(self):
        # PDF text breaks a note across lines; the line before a stake word often holds its condition.
        page = '1. 지원 내용\n월 20만원씩 지급\n※ 국토부 청년월세에 최종 선정될 경우,\n기 지급된 지원금 전액 환수\n문의는 다산콜센터\n\n4. 신청 방법 안내'
        self.assertEqual(flagged_lines(['표지 쪽입니다', page]),
                         [{'page': 2, 'text': '※ 국토부 청년월세에 최종 선정될 경우, 기 지급된 지원금 전액 환수 문의는 다산콜센터'}])

    def test_issues_come_from_the_scan_and_unfound_clauses_drop(self):
        clauses = [{'id': 'c1', 'page': 1, 'quote': '임차인은 월세를 지원받는다.', 'loses': '빠질 수 있다'},
                   {'id': 'c2', 'page': 1, 'quote': '문서에 없는 문장이에요', 'loses': '빠질 수 있다'}]
        result = {'clauses': clauses, 'items': [{'clause_id': 'c1'}]}
        keep_found_clauses([TEXT], result)
        self.assertEqual([clause['id'] for clause in result['clauses']], ['c1'])
        with self.assertRaisesRegex(ValueError, 'c9'):
            keep_found_clauses([TEXT], {'clauses': clauses, 'items': [{'clause_id': 'c9'}]})


class PlanTests(SimpleTestCase):
    def test_server_fixes_the_phases_and_the_moderator_fills_the_debate(self):
        steps = lambda *stages: [{'stage': stage} for stage in stages]
        self.assertEqual(next_stage([]), 'issues')
        self.assertEqual(next_stage(steps('issues')), 'debate')
        self.assertEqual(next_stage(steps('issues', 'debate', 'debate')), 'debate')
        self.assertEqual(next_stage(steps('issues', 'debate', 'close')), 'final')
        self.assertIsNone(next_stage(steps('issues', 'debate', 'close', 'final')))
        self.assertEqual([next_phase(steps(*s)) for s in ((), ('issues',), ('issues', 'debate', 'close'), ('final',))],
                         ['discussion', 'review', 'proposal', None])

    def test_claims_are_counted_per_issue(self):
        step = lambda role, issue, n: {'stage': 'debate', 'role': role, 'result': {'items': [{'id': f's{n}-i1'}]}, 'moderator': {'next': [{'issue_id': issue}]}}
        context = [step(0, 'a', 2), step(1, 'b', 3), step(2, 'a', 4), step(0, 'a', 5)]
        self.assertEqual(assigned_claim(context, 'c', 2), {'issue_id': 'c', 'claim_id': None, 'reply_id': None})
        self.assertEqual(assigned_claim(context, 'b', 0), {'issue_id': 'b', 'claim_id': 's3-i1', 'reply_id': None})
        self.assertEqual(assigned_claim(context, 'a', 1), {'issue_id': 'a', 'claim_id': 's2-i1', 'reply_id': 's5-i1'})
        self.assertEqual(assigned_claim(context, 'a', 0), {'issue_id': 'a', 'claim_id': 's4-i1', 'reply_id': None})

    def test_moderator_decisions_are_checked(self):
        decision = lambda **extra: {'summary': 's', 'close': False, 'speaker': 1, 'question': 'q', 'shifted_by': 'none', **extra}
        validate_moderator([TEXT], decision(), 3, 0)
        for bad in (decision(speaker=0), decision(speaker=3), decision(speaker=-1),
                    decision(summary='토론을 承担한다'), decision(question='서준수 씨처럼 답해 주세요.')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_moderator([TEXT], bad, 3, 0)

    def test_low_relevance_roles_speak_only_over_a_statement_that_shifts_a_cost_onto_them(self):
        decision = lambda **extra: {'summary': 's', 'close': False, 'speaker': 1, 'question': 'q', 'shifted_by': 'none', **extra}
        statements = {'s2-i1': 0, 's4-i1': 2}
        for bad in (decision(speaker=2), decision(speaker=2, shifted_by='s4-i1')):  # Not without a statement, nor over its own.
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, '관련이 낮은'):
                validate_moderator([TEXT], bad, 3, 0, low=[2], statements=statements)
        validate_moderator([TEXT], decision(speaker=2, shifted_by='s2-i1'), 3, 0, low=[2], statements=statements)
        closing = decision(close=True, speaker=-1)
        with self.assertRaisesRegex(ValueError, '아직 발언하지 않은 관련 역할\\(1\\)'):
            validate_moderator([TEXT], closing, 3, 0, low=[2], spoken=[0])
        validate_moderator([TEXT], closing, 3, 0, low=[2], spoken=[0, 1])  # Role 2 never has to speak.

    def test_an_issue_closes_only_after_the_opener_answers_once_more(self):
        closing = {'summary': 's', 'close': True, 'speaker': -1, 'question': 'q', 'shifted_by': 'none'}
        with self.assertRaisesRegex(ValueError, '발언이 3개'):
            validate_moderator([TEXT], closing, 2, 1, spoken=[0, 1], statements={'s2-i1': 0, 's3-i1': 1})
        validate_moderator([TEXT], closing, 2, 0, spoken=[0, 1], statements={'s2-i1': 0, 's3-i1': 1, 's4-i1': 0})

    def test_issue_relevance_marks_are_checked(self):
        from .agents.validation import validate_relevance
        validate_relevance([{'low_relevance': []}, {'low_relevance': [2]}], 3)
        for low in ([1, 2], [3], [0, 0], [-1]):
            with self.subTest(low=low), self.assertRaises(ValueError):
                validate_relevance([{'low_relevance': low}], 3)

    def test_pending_issue_follows_the_order_until_closed(self):
        from .agents.memory.context import pending_issue
        from .agents.planning import MAX_STATEMENTS
        issues = {'stage': 'issues', 'result': {'items': [{'id': 'a'}, {'id': 'b'}]}}
        said = lambda issue, n: [{'stage': 'debate', 'role': 0, 'result': {'items': []}, 'moderator': {'next': [{'issue_id': issue}]}}] * n
        closed = lambda issue: [{'stage': 'issue_close', 'role': None, 'result': {'items': []}, 'moderator': {'closed': issue}}]
        self.assertEqual(pending_issue([issues]), ({'id': 'a'}, 0))
        self.assertEqual(pending_issue([issues] + said('a', 5)), ({'id': 'a'}, 5))  # No fixed count: it goes on until the moderator closes it.
        self.assertEqual(pending_issue([issues] + said('a', 2) + closed('a')), ({'id': 'b'}, 0))
        self.assertEqual(pending_issue([issues] + said('a', MAX_STATEMENTS)), ({'id': 'b'}, 0))  # The safety limit.
        self.assertEqual(pending_issue([issues] + said('a', 2) + closed('a') + said('b', 2) + closed('b')), (None, 0))


class ProviderTests(SimpleTestCase):
    def test_vibehub_model_key_is_used_when_openai_settings_are_absent(self):
        hub = {'MINIAPP_LLM_API_KEY': 'hub-key', 'MINIAPP_LLM_BASE_URL': 'https://hub.example/v1/', 'POLICYLENS_API_MODE': 'chat_completions'}
        with patch('server.integrations.transport.dotenv_values', return_value={}), patch.dict('os.environ', hub, clear=True):
            self.assertEqual(transport.configuration()[0], 'hub-key')
            self.assertEqual(transport.provider(), ('https://hub.example/v1', 'chat_completions'))
            with patch.dict('os.environ', {'OPENAI_API_KEY': 'own-key'}):
                self.assertEqual(transport.configuration()[0], 'own-key')

    def test_health_check_answers_any_host(self):
        response = Client().get('/healthz', HTTP_HOST='10.0.0.7:3000')
        self.assertEqual((response.status_code, response.json()), (200, {'ok': True}))


class ReviewFlowTests(TestCase):
    def setUp(self):
        self.config = patch('server.integrations.transport.configuration', return_value=('test-key', 'test-model'))
        self.config.start()
        self.addCleanup(self.config.stop)

    def create_run(self, analysis=ANALYSIS):
        with patch('server.integrations.transport.call', return_value=response(analysis)):
            result = self.client.post('/', {'text': TEXT})
        self.assertEqual(result.status_code, 302)
        return ReviewRun.objects.latest('id')

    def run_steps(self, run, count, reply=report_response, **extra):
        results = []
        with patch('server.integrations.transport.call', side_effect=reply) as model:
            for _ in range(count):
                run.refresh_from_db()
                results.append(self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(len(run.steps))}, **extra))
        return model, results

    def run_to_end(self, run, reply=report_response):
        with patch('server.integrations.transport.call', side_effect=reply) as model:
            for _ in range(30):
                run.refresh_from_db()
                if run.steps and run.steps[-1]['stage'] == 'final':
                    break
                self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(len(run.steps))})
        return model

    def completed_run(self, analysis=ANALYSIS, selected='0'):
        run = self.create_run(analysis)
        self.client.post(f'/reviews/{run.pk}/select/', {'role': selected})
        self.run_to_end(run)
        run.refresh_from_db()
        return run

    def test_three_roles_full_flow_and_duplicate_cursor(self):
        run = self.create_run()
        self.assertContains(self.client.get(f'/reviews/{run.pk}/'), '임차인')
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        with patch('server.integrations.transport.call', side_effect=report_response) as model:
            for _ in range(7):
                run.refresh_from_db()
                self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(len(run.steps))})
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '6'})
            # Issues 1, opening 1, two moderated turns 2 each, the moderator closing the issue 1, close without a call, final 1.
            self.assertEqual(model.call_count, 8)
        run.refresh_from_db()
        self.assertEqual([(step['stage'], step['role']) for step in run.steps],
                         [('issues', None), ('debate', 0), ('debate', 1), ('debate', 2), ('issue_close', None), ('close', None), ('final', None)])
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=proposal'), '주의 조항 정리')

    def test_two_roles_complete_the_same_way(self):
        run = self.completed_run(TWO_ROLES, '1')
        self.assertEqual([step['role'] for step in run.steps if step['stage'] == 'debate'], [1, 0, 1])
        review = self.client.get(f'/reviews/{run.pk}/?page=review')
        self.assertContains(review, 'id="s2-i1"')
        self.assertContains(review, 'id="s3-i1"')
        self.assertContains(review, '역할 2개')
        self.assertEqual(self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '7'}).status_code, 302)

    def test_each_issue_gets_its_statements_and_opens_with_the_users_role(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '1'})
        model = self.run_to_end(run, two_issues)
        run.refresh_from_db()
        debate = [step for step in run.steps if step['stage'] == 'debate']
        self.assertEqual([step['role'] for step in debate], [1, 2, 0, 1, 2, 0])
        self.assertEqual([step['moderator']['next'][0]['issue_id'] for step in debate], ['s1-i1'] * 3 + ['s1-i2'] * 3)
        self.assertEqual(run.steps[-2]['result']['summary'], '모든 쟁점의 토론을 마쳤어요.')
        calls = [(stage_of(call.args[0]), data_of(call.args[0])) for call in model.call_args_list]
        openers = [data for stage, data in calls if stage == 'debate' and data['assigned_claims'][0]['claim_id'] is None]
        self.assertEqual([(data['acting_role']['name'], data['moderator_question']) for data in openers], [('임대인', ''), ('임대인', '')])
        self.assertEqual([data['current_issue_id'] for stage, data in calls if stage == 'moderator'], ['s1-i1'] * 3 + ['s1-i2'] * 3)
        self.assertEqual(model.call_count, 1 + 2 * 6 + 1)  # Issues, two issues of 1 opener, 2 moderated turns and 1 closing call, final.

    def test_the_moderator_decides_when_an_issue_ends(self):
        run = self.create_run(TWO_ROLES)
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        reply = lambda payload, key: response(moderation(data_of(payload), statements=3)) if stage_of(payload) == 'moderator' else two_issues(payload, key)
        self.run_to_end(run, reply)
        run.refresh_from_db()
        self.assertEqual([(step['stage'], step['role']) for step in run.steps if step['stage'] in ('debate', 'issue_close')],
                         [('debate', 0), ('debate', 1), ('debate', 0), ('issue_close', None)] * 2)
        closing = run.steps[4]
        self.assertEqual((closing['moderator']['closed'], closing['result']['summary']), ('s1-i1', '새 의견이 없어요'))
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=review'), '새 의견이 없어요')

    def test_an_issue_the_moderator_never_closes_stops_at_the_safety_limit(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        reply = lambda payload, key: response(moderation(data_of(payload), statements=99)) if stage_of(payload) == 'moderator' else report_response(payload, key)
        with patch('server.agents.memory.context.MAX_STATEMENTS', 4):
            self.run_to_end(run, reply)
        run.refresh_from_db()
        self.assertEqual([step['stage'] for step in run.steps], ['issues'] + ['debate'] * 4 + ['close', 'final'])

    def test_the_first_role_the_issue_touches_opens_it_when_the_users_role_does_not(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        def reply(payload, key):
            result = result_for(payload)
            if stage_of(payload) == 'issues':
                result['items'][0]['low_relevance'] = [0]
            return response(result)
        self.run_steps(run, 1, reply)
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=discussion'), '<span class="low-tag">관련 낮음</span>')
        self.run_to_end(run, reply)
        run.refresh_from_db()
        self.assertEqual([step['role'] for step in run.steps if step['stage'] == 'debate'], [1, 2, 1])

    def test_bad_moderator_choice_is_repaired_once(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 2)
        same = {'summary': 's', 'close': False, 'speaker': 0, 'question': 'q', 'shifted_by': 'none'}
        good = dict(same, speaker=2)
        debate = {'summary': 's', 'items': [{**ITEMS['debate'], 'citation': CITATION, 'target_ids': ['s1-i1', 's2-i1']}]}
        with patch('server.integrations.transport.call', side_effect=[response(same), response(good), response(debate)]) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '2'})
        run.refresh_from_db()
        self.assertEqual((run.error, len(run.steps), run.steps[2]['role']), ('', 3, 2))
        self.assertIn('직전 발언자', data_of(model.call_args_list[1].args[0])['validation_error'])
        self.assertNotIn('selected_role', data_of(model.call_args_list[0].args[0]))

    def test_unknown_target_id_is_repaired_once(self):
        # The schema does not list the IDs (a schema that changes every turn breaks the prompt cache), so the server's check is the guard.
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 2)
        turn = {'summary': 's', 'close': False, 'speaker': 2, 'question': 'q', 'shifted_by': 'none'}
        stray = {'summary': 's', 'items': [{**ITEMS['debate'], 'citation': CITATION, 'target_ids': ['s1-i1', 's2-i1', 's9-i1']}]}
        debate = {'summary': 's', 'items': [{**ITEMS['debate'], 'citation': CITATION, 'target_ids': ['s1-i1', 's2-i1']}]}
        with patch('server.integrations.transport.call', side_effect=[response(turn), response(stray), response(debate)]) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '2'})
        run.refresh_from_db()
        self.assertEqual((run.error, len(run.steps)), ('', 3))
        self.assertIn('참조할 수 없는 발언 ID', data_of(model.call_args_list[2].args[0])['validation_error'])

    def test_moderator_calls_a_low_relevance_role_over_the_statement_that_shifts_a_cost(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        def reply(payload, key):
            result = result_for(payload)
            if stage_of(payload) == 'issues':
                result['items'][0]['low_relevance'] = [2]
                return response(result)
            if stage_of(payload) == 'moderator':
                return response({'summary': 's', 'close': False, 'speaker': 2, 'question': '임차인 발언대로면 지자체 업무가 늘어요. 답해 주세요.', 'shifted_by': 's2-i1'})
            return response(result)
        self.run_steps(run, 3, reply)
        run.refresh_from_db()
        called = run.steps[2]
        self.assertEqual((called['role'], called['moderator']['next'][0]['shifted_by']), (2, 's2-i1'))
        self.assertIn('지자체 업무가 늘어요', self.client.get(f'/reviews/{run.pk}/?page=review').content.decode())

    def test_user_moves_on_after_three_statements_without_a_model_call(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        headers = {'HTTP_ACCEPT': 'application/json'}
        reply = lambda payload, key: response(moderation(data_of(payload), statements=99)) if stage_of(payload) == 'moderator' else two_issues(payload, key)
        self.run_steps(run, 3, reply)
        run.refresh_from_db()
        early_bar = self.client.get(f'/reviews/{run.pk}/status/', **headers).json()['skip_html']
        self.assertIn('disabled', early_bar)
        self.assertIn('발언 1개 뒤에', early_bar)
        early = self.client.post(f'/reviews/{run.pk}/skip/', {'cursor': '3'}, **headers)
        self.assertEqual(early.status_code, 400)
        self.assertIn('3개 이상', early.json()['message'])
        self.run_steps(run, 1, reply)
        state = self.client.get(f'/reviews/{run.pk}/status/', **headers).json()
        self.assertIn('다음 쟁점으로', state['skip_html'])
        self.assertNotIn('disabled', state['skip_html'])
        self.assertEqual(self.client.post(f'/reviews/{run.pk}/skip/', {'cursor': '3'}, **headers).status_code, 409)  # Stale cursor.
        with patch('server.integrations.transport.call') as model:
            skipped = self.client.post(f'/reviews/{run.pk}/skip/', {'cursor': '4'}, **headers)
            model.assert_not_called()
        self.assertEqual(skipped.status_code, 200)
        run.refresh_from_db()
        self.assertEqual((run.steps[-1]['stage'], run.steps[-1]['moderator']['closed'], run.steps[-1]['moderator']['by']), ('issue_close', 's1-i1', 'user'))
        self.assertIn('쟁점 02', skipped.json()['current_issue_html'])
        self.assertIn('사용자가 충분하다고 보고', skipped.json()['steps_html'])
        self.run_steps(run, 3, reply)
        run.refresh_from_db()
        self.assertEqual([step['moderator']['next'][0]['issue_id'] for step in run.steps[-3:]], ['s1-i2'] * 3)
        self.assertIn('토론 마치기', self.client.get(f'/reviews/{run.pk}/status/', **headers).json()['skip_html'])  # The last issue.
        self.client.post(f'/reviews/{run.pk}/skip/', {'cursor': '8'}, **headers)
        run.refresh_from_db()
        self.assertEqual(next_stage(run.steps), 'debate')
        self.run_steps(run, 1, reply)  # Nothing left: the debate closes, then the final step reads which issues the user cut short.
        self.assertEqual([step['moderator'].get('by') for step in run.steps if step['stage'] == 'issue_close'], ['user', 'user'])

    def test_moderator_notes_new_issues_without_debating_them(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 2)
        def call(arguments, number):
            return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': f'c{number}', 'name': 'note_issue', 'arguments': json.dumps(arguments)}]}
        note = {'issue': '새로 부딪힌 조항', 'reason': '임대인 협조 의무와 부딪혀요', 'page': 1, 'quote': '임대인은 임대차 신고에 협조한다.', 'search_terms': ['임대차 신고']}
        seen, payloads = [], []
        def reply(payload, key):
            payloads.append(payload)
            if stage_of(payload) != 'moderator':
                return report_response(payload, key)
            seen.append(payload)
            if len(seen) == 1:
                return call({**note, 'quote': '문서에 없는 인용입니다'}, 1)  # Rejected back to the model, nothing saved.
            if len(seen) == 2:
                return call(note, 2)
            return response(moderation(data_of(payload)))
        _, results = self.run_steps(run, 1, reply, HTTP_ACCEPT='application/json')
        outputs = [item['output'] for item in seen[2]['input'] if item.get('type') == 'function_call_output']
        self.assertIn('error', json.loads(outputs[0]))
        self.assertEqual(json.loads(outputs[1]), {'saved': True})
        self.assertEqual(list(run.notes.values_list('step', 'during', 'issue', 'page')), [(3, 's1-i1', '새로 부딪힌 조항', 1)])
        self.assertIn('새로 부딪힌 조항', results[0].json()['new_issues_html'])
        review = self.client.get(f'/reviews/{run.pk}/?page=review').content.decode()
        panel = review.split('id="new-issues-section"')[1]
        note_id = f'note-{run.notes.get().pk}'
        self.assertIn(f'<article class="issue-card" id="{note_id}">', panel)
        self.assertIn('쟁점 01 토론 중', panel)
        self.assertIn(f'href="#{note_id}"', review.split('id="new-issues-section"')[0])  # The moderator's bubble points to the note.
        self.run_to_end(run, reply)
        run.refresh_from_db()
        self.assertEqual({step['moderator']['next'][0]['issue_id'] for step in run.steps if step['stage'] == 'debate'}, {'s1-i1'})  # Never debated.
        self.assertEqual(data_of(seen[-1])['noted_issues'][0]['issue'], '새로 부딪힌 조항')
        final = data_of(next(payload for payload in reversed(payloads) if stage_of(payload) == 'final'))
        self.assertEqual(final['noted_issues'], [{'issue': '새로 부딪힌 조항', 'reason': '임대인 협조 의무와 부딪혀요', 'citation': {'page': 1, 'quote': '임대인은 임대차 신고에 협조한다.'}, 'added': False}])

    def test_user_adds_a_note_to_the_debate_after_the_original_issues(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        headers = {'HTTP_ACCEPT': 'application/json'}
        self.run_steps(run, 2)
        note = {'issue': '새로 부딪힌 조항', 'reason': '임대인 협조 의무와 부딪혀요', 'page': 1, 'quote': '임대인은 임대차 신고에 협조한다.', 'search_terms': ['임대차 신고']}
        payloads, moderated = [], []
        def reply(payload, key):
            payloads.append(payload)
            if stage_of(payload) == 'moderator' and not moderated:
                moderated.append(payload)  # The first moderator call notes one clause, then the debate goes on.
                return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': 'c1', 'name': 'note_issue', 'arguments': json.dumps(note)}]}
            return report_response(payload, key)
        self.run_steps(run, 1, reply)
        run.refresh_from_db()
        saved = run.notes.get()
        self.assertEqual(saved.search_terms, ['임대차 신고'])  # Kept for the evidence search if the user adds the note.
        url = f'/reviews/{run.pk}/notes/{saved.pk}/debate/'
        self.assertIn(f'data-add-note="{url}"', self.client.get(f'/reviews/{run.pk}/status/', **headers).json()['new_issues_html'])
        self.assertEqual(self.client.post(url, {'cursor': '2'}, **headers).status_code, 409)  # Stale cursor.
        with patch('server.integrations.transport.call') as model:
            added = self.client.post(url, {'cursor': '3'}, **headers)
            model.assert_not_called()
        self.assertEqual(added.status_code, 200)
        self.assertIn('토론에 추가했어요', added.json()['new_issues_html'])
        self.assertIn('쟁점 02', added.json()['new_issues_html'])
        self.assertEqual(self.client.post(url, {'cursor': '3'}, **headers).status_code, 400)  # Already added.
        self.run_to_end(run, reply)
        run.refresh_from_db()
        issues = [step['moderator']['next'][0]['issue_id'] for step in run.steps if step['stage'] == 'debate']
        self.assertEqual(issues, ['s1-i1'] * 3 + [f'note-{saved.pk}'] * 3)  # Debated after the original issue, like any other.
        self.assertEqual([step['moderator']['closed'] for step in run.steps if step['stage'] == 'issue_close'], ['s1-i1', f'note-{saved.pk}'])
        final = data_of(next(payload for payload in reversed(payloads) if stage_of(payload) == 'final'))
        self.assertTrue(final['noted_issues'][0]['added'])
        self.assertEqual(final['history'][-1]['stage'], 'added_issues')
        review = self.client.get(f'/reviews/{run.pk}/?page=review').content.decode()
        self.assertIn('쟁점 02 · 새로 부딪힌 조항', review)  # The divider in the chat.
        self.assertNotIn('data-add-note', review)  # The debate is closed.
        self.assertEqual(self.client.post(url, {'cursor': str(len(run.steps))}, **headers).status_code, 400)
        # Page 5 traces the added note to the caution items that cite its statements; an undebated note says so.
        said = next(step for step in numbered_steps(run.steps) if step['stage'] == 'debate' and step['moderator']['next'][0]['issue_id'] == f'note-{saved.pk}')
        run.steps[-1]['result']['items'][0]['target_ids'] = [said['result']['items'][0]['id']]
        run.save()
        IssueNote.objects.create(run=run, step=3, during='s1-i1', issue='토론하지 않은 조항', reason='이유', page=1, quote='임차인은 월세를 지원받는다.')
        proposal = self.client.get(f'/reviews/{run.pk}/?page=proposal').content.decode()
        cited = numbered_steps(run.steps)[-1]['result']['items'][0]['id']
        self.assertIn(f'반영한 주의 조항 <a href="#{cited}">01</a>', proposal)
        self.assertIn('토론하지 않은 메모예요.', proposal)
        self.assertNotIn('id="note-outcomes"', self.client.get(f'/reviews/{run.pk}/?page=review').content.decode())

    def test_a_clause_already_noted_is_not_noted_again(self):
        from .agents.tools.notes import note_issue
        notes = []
        arguments = lambda quote: {'type': 'function_call', 'name': 'note_issue', 'arguments': json.dumps({'issue': '쟁점', 'reason': '이유', 'page': 1, 'quote': quote, 'search_terms': [' 임대차 신고 ', '']})}
        self.assertEqual(json.loads(note_issue([TEXT], notes, arguments('임대인은 임대차 신고에 협조한다.'))), {'saved': True})
        self.assertEqual(notes[0]['search_terms'], ['임대차 신고'])
        self.assertIn('이미', json.loads(note_issue([TEXT], notes, arguments('임대인은  임대차 신고에 협조한다.')))['error'])
        self.assertIn('error', json.loads(note_issue([TEXT], notes, {'name': 'note_issue', 'arguments': '{}'})))
        self.assertEqual(len(notes), 1)

    def test_role_count_limits_are_enforced(self):
        for roles in (ANALYSIS['roles'][:1], ANALYSIS['roles'] + [role('시민')]):
            with self.subTest(count=len(roles)), patch('server.integrations.transport.call', return_value=response(dict(ANALYSIS, roles=roles))) as model:
                page = self.client.post('/', {'text': TEXT}, follow=True)
                self.assertEqual(model.call_count, 2)
                self.assertContains(page, '2~3명')
                self.assertContains(page, '문서 분석 재시도')

    def test_a_name_in_a_persona_goes_back_for_repair(self):
        named = role('임차인')
        named['persona'] = {**named['persona'], 'profile': '김하늘 씨는 혼자 산다.'}
        with patch('server.integrations.transport.call', side_effect=[response(dict(ANALYSIS, roles=[named, role('임대인')])), response(ANALYSIS)]) as model:
            self.client.post('/', {'text': TEXT})
        self.assertIn('사람 이름', data_of(model.call_args_list[1].args[0])['validation_error'])
        self.assertEqual(ReviewRun.objects.latest('id').analysis, ANALYSIS)

    def test_insufficient_document_explains_without_repair(self):
        result = dict(ANALYSIS, status='insufficient', roles=[], selection_note='역할 구분이 드러나지 않습니다.')
        with patch('server.integrations.transport.call', return_value=response(result)) as model:
            page = self.client.post('/', {'text': TEXT}, follow=True)
            self.assertEqual(model.call_count, 1)
        self.assertContains(page, '역할 구분이 드러나지 않습니다.')
        run = ReviewRun.objects.latest('id')
        self.assertEqual(run.analysis, {})
        with patch('server.integrations.transport.call', return_value=response(ANALYSIS)) as model:
            self.client.post(f'/reviews/{run.pk}/analyze/')
            self.client.post(f'/reviews/{run.pk}/analyze/')
            self.assertEqual(model.call_count, 1)
        run.refresh_from_db()
        self.assertEqual(run.analysis, ANALYSIS)

    def test_failed_first_analysis_keeps_document_for_retry(self):
        with patch('server.integrations.transport.call', side_effect=TimeoutError('timeout')):
            page = self.client.post('/', {'text': TEXT}, follow=True)
        self.assertContains(page, '문서 분석 재시도')
        self.assertEqual(ReviewRun.objects.latest('id').pages, [TEXT])

    def test_implied_role_is_labelled(self):
        run = self.create_run()
        self.assertContains(self.client.get(f'/reviews/{run.pk}/'), '문서에 직접 언급되지 않은 역할이에요.', count=1)

    def test_roles_get_an_invented_persona_that_agents_speak_as(self):
        run = self.create_run()
        invented = [r['persona'] for r in ANALYSIS['roles']]
        self.assertEqual(run.personas, invented)
        summary = self.client.get(f'/reviews/{run.pk}/')
        self.assertContains(summary, 'AI가 지어낸 가상 인물')
        self.assertNotContains(summary, 'Nemotron')
        for detail in ('20대 후반', '편의점 판매원', '혼자 사는 사람', '매달 나가는 돈'):
            self.assertNotContains(summary, detail)
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        model, _ = self.run_steps(run, 2)
        issues, opening = [data_of(call.args[0]) for call in model.call_args_list]
        self.assertEqual([r['persona'] for r in issues['roles']], invented)
        self.assertEqual(opening['acting_role']['persona'], invented[0])

    def test_answers_to_the_roles_questions_go_everywhere_the_persona_goes(self):
        run = self.create_run()
        self.assertContains(self.client.get(f'/reviews/{run.pk}/'), 'name="answer-1-0"')
        invented = [r['persona'] for r in ANALYSIS['roles']]
        picked = self.client.post(f'/reviews/{run.pk}/select/', {'role': '0', 'answer-0-0': '  네, 월세 50만 원이에요 ', 'answer-0-1': '', 'answer-1-0': '다른 역할 답'})
        self.assertTrue(picked['Location'].endswith('?start=1'))  # Still straight on to the issue step.
        run.refresh_from_db()
        answers = [{'question': '지금 월세로 살고 있나요?', 'answer': '네, 월세 50만 원이에요'}]
        mine = {**invented[0], 'user_answers': answers}
        self.assertEqual(run.personas, [mine, *invented[1:]])
        self.assertNotContains(self.client.get(f'/reviews/{run.pk}/?page=summary'), 'name="answer-0-0"')
        model, _ = self.run_steps(run, 2)
        issues, opening = [data_of(call.args[0]) for call in model.call_args_list]
        self.assertEqual(issues['roles'][0]['persona'], mine)
        self.assertEqual(opening['acting_role']['persona'], mine)
        self.run_to_end(run)
        with patch('server.integrations.transport.call', return_value=response({'items': [baseline_item('단일 답변')]})) as model:
            self.client.post(f'/reviews/{run.pk}/compare/run/')
        self.assertEqual(data_of(model.call_args.args[0])['me'], answers)

    def test_a_demo_asks_no_questions(self):
        run = self.create_run()
        run.demo = 'rent'
        run.save()
        self.assertNotContains(self.client.get(f'/reviews/{run.pk}/'), 'name="answer-0-0"')
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0', 'answer-0-0': '네'})
        run.refresh_from_db()
        self.assertEqual(run.personas, [r['persona'] for r in ANALYSIS['roles']])

    def test_older_runs_keep_their_dataset_persona_without_the_name(self):
        run = self.create_run()
        run.personas = [None, {'uuid': 'old', 'persona': '김하늘 씨는 예전에 저장된 인물입니다.', 'professional_persona': '하늘 씨는 손이 빠릅니다.', 'family_persona': '김하늘 씨가 혼자 삽니다.'}, None]
        run.save()
        self.assertContains(self.client.get(f'/reviews/{run.pk}/'), 'Nemotron-Personas-Korea(CC BY 4.0)')
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '1'})
        model, _ = self.run_steps(run, 2)
        self.assertEqual(data_of(model.call_args_list[1].args[0])['acting_role']['persona']['family_persona'], '혼자 삽니다.')
        self.assertNotIn('하늘', json.dumps([call.args[0] for call in model.call_args_list], ensure_ascii=False))

    def test_a_persons_name_in_a_statement_goes_back_for_repair(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 1)
        named = {'summary': 's', 'items': [{**ITEMS['debate'], 'reason': '서준수 씨처럼 첫 경력을 준비하는 청년은 불리합니다.', 'citation': CITATION, 'target_ids': ['s1-i1']}]}
        plain = {'summary': 's', 'items': [{**named['items'][0], 'reason': '첫 경력을 준비하는 청년은 불리합니다.'}]}
        with patch('server.integrations.transport.call', side_effect=[response(named), response(plain)]) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        run.refresh_from_db()
        self.assertIn('사람 이름', data_of(model.call_args_list[1].args[0])['validation_error'])
        self.assertEqual(run.steps[1]['result']['items'][0]['reason'], '첫 경력을 준비하는 청년은 불리합니다.')
        validate_report(['담당자 홍길동 씨에게 제출한다.'], {'summary': 's', 'items': [{**ISSUE, 'reason': '홍길동 씨에게 내야 합니다.', 'citation': {'page': 1, 'quote': '담당자 홍길동 씨에게 제출한다.'}}]}, 'issues', [])
        self.assertEqual(run.analysis, ANALYSIS)

    def test_final_result_never_names_the_review_steps(self):
        item = {**ITEMS['final'], 'citation': {'page': 1, 'quote': '공고일 기준으로 판단한다.'}, 'target_ids': []}
        with self.assertRaisesMessage(ValueError, '검토 과정'):
            validate_report(['공고일 기준으로 판단한다.'], {'summary': 's', 'items': [{**item, 'uncertainty': '사회자가 닫은 쟁점이에요.'}]}, 'final', [])
        validate_report(['공고일 기준으로 판단한다.'], {'summary': 's', 'items': [item]}, 'final', [])
        validate_report(['공청회에서 토론한다.'], {'summary': 's', 'items': [{**item, 'reason': '공청회 토론에 나가야 해요.', 'citation': {'page': 1, 'quote': '공청회에서 토론한다.'}}]}, 'final', [])

    def test_load_personas_stores_a_sample(self):
        row = {'uuid': 'p1', 'persona': '요약', 'professional_persona': '직업', 'family_persona': '가족', 'sex': '남자', 'age': 30,
               'marital_status': '미혼', 'family_type': '1인 가구', 'housing_type': '아파트', 'education_level': '대학교',
               'occupation': '사무원', 'district': '서울-강남구', 'province': '서울', 'country': '대한민국', 'arts_persona': '쓰지 않는 칸'}
        class Body:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return json.dumps({'rows': [{'row_idx': 0, 'row': row}]}).encode()
        with patch('server.management.commands.load_personas.urlopen', return_value=Body()) as opened, \
                patch('server.management.commands.load_personas.time.sleep'):
            call_command('load_personas', '--count', '200', stdout=StringIO())
        self.assertEqual(opened.call_count, 2)
        self.assertEqual(list(Persona.objects.values_list('uuid', 'age', 'occupation')), [('p1', 30, '사무원')])

    def test_speaking_roles_do_not_learn_user_choice(self):
        # The issues step and the moderator steer the debate to what the user must watch; the speakers argue from their own cards alone.
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '2'})
        model, _ = self.run_steps(run, 7)
        calls = [(stage_of(call.args[0]), data_of(call.args[0])) for call in model.call_args_list]
        for stage, data in calls:
            with self.subTest(stage=stage):
                self.assertNotIn('selected_role', data)
                self.assertEqual('user_role' in data, stage in ('issues', 'final'))
                self.assertEqual('user_role_index' in data, stage == 'moderator')
                self.assertEqual('acting_role' in data, stage == 'debate')
        self.assertEqual(calls[0][1]['user_role']['name'], '지자체')
        debate = [data for stage, data in calls if stage == 'debate']
        self.assertEqual([data['acting_role']['name'] for data in debate], ['지자체', '임차인', '임대인'])
        self.assertEqual(calls[-1][1]['user_role']['name'], '지자체')
        self.assertEqual({step['stage'] for step in calls[-1][1]['history']}, {'issues', 'debate', 'issue_close'})

    def test_debate_turns_answer_the_statements_on_their_issue(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        model = self.run_to_end(run)
        debate = [data_of(call.args[0]) for call in model.call_args_list if stage_of(call.args[0]) == 'debate']
        self.assertEqual([data['assigned_claims'] for data in debate], [
            [{'issue_id': 's1-i1', 'claim_id': None, 'reply_id': None}],
            [{'issue_id': 's1-i1', 'claim_id': 's2-i1', 'reply_id': None}],
            [{'issue_id': 's1-i1', 'claim_id': 's2-i1', 'reply_id': 's3-i1'}]])
        self.assertEqual([data['moderator_question'] for data in debate], ['', '앞 발언에 답해 주세요.', '앞 발언에 답해 주세요.'])
        self.assertEqual([[h['speaker'] for h in data['history'] if h['stage'] == 'debate'] for data in debate],
                         [[], ['임차인'], ['임차인', '임대인']])
        self.assertEqual(debate[0]['acting_role']['red_line'], '양보하기 어려운 것')

    def test_one_item_per_turn_and_at_most_three_issues(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        item = lambda stage, **extra: {**ITEMS[stage], 'citation': CITATION, **extra}
        four = {'summary': 's', 'items': [item('issues')] * 4, 'clauses': CLAUSES, 'excluded': ['x']}
        with patch('server.integrations.transport.call', return_value=response(four)) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
            self.assertEqual(model.call_count, 2)
        run.refresh_from_db()
        self.assertIn('최대 3개', run.error)
        self.assertEqual(len(run.steps), 0)
        self.run_steps(run, 1)
        two = {'summary': 's', 'items': [item('debate', target_ids=['s1-i1'])] * 2}
        with patch('server.integrations.transport.call', return_value=response(two)):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        run.refresh_from_db()
        self.assertIn('하나만', run.error)
        self.assertEqual(len(run.steps), 1)

    def test_prompts_match_the_moderated_flow(self):
        prompts = settings.BASE_DIR / 'prompts'
        self.assertFalse((prompts / 'independent.md').exists())
        self.assertIn('최대 3개', (prompts / 'issues.md').read_text(encoding='utf-8'))
        self.assertIn('쟁점 하나', (prompts / 'debate.md').read_text(encoding='utf-8'))
        moderator = (prompts / 'moderator.md').read_text(encoding='utf-8')
        self.assertIn('note_issue', moderator)
        self.assertIn('정해진 발언 수는 없다', moderator)
        self.assertIn('low_relevance', (prompts / 'issues.md').read_text(encoding='utf-8'))
        self.assertIn('shifted_by', moderator)
        self.assertIn('moderator.by가 user', (prompts / 'final.md').read_text(encoding='utf-8'))
        self.assertIn('stake', (prompts / 'debate.md').read_text(encoding='utf-8'))
        self.assertIn('○○ 씨', (prompts / 'common.md').read_text(encoding='utf-8'))

    def test_debate_targets_exclude_own_statement_and_schemas_stay_fixed(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        model, _ = self.run_steps(run, 6, two_issues)
        payload = model.call_args_list[-1].args[0]
        self.assertEqual(data_of(payload)['acting_role']['name'], '임차인')
        self.assertEqual(data_of(payload)['allowed_target_ids'], ['s1-i1', 's1-i2', 's3-i1', 's4-i1'])
        # The model server caches a prompt up to its first change and the schema comes first, so turns must share one schema.
        schemas = {stage: {json.dumps(call.args[0]['text']['format']['schema']) for call in model.call_args_list if stage_of(call.args[0]) == stage}
                   for stage in ('debate', 'moderator')}
        self.assertEqual({stage: len(found) for stage, found in schemas.items()}, {'debate': 1, 'moderator': 1})
        self.assertNotIn('target_ids', report('issues')['properties']['items']['items']['properties'])

    def test_validation_failure_is_repaired_once_with_feedback(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        result = lambda quote: {'summary': 's', 'items': [{**ITEMS['issues'], 'citation': {'page': 1, 'quote': quote}}], 'clauses': CLAUSES, 'excluded': ['x']}
        wrong, right = result('문서에 없는 인용입니다'), result(CITATION['quote'])
        with patch('server.integrations.transport.call', side_effect=[response(wrong), response(right)]) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertEqual(len(run.steps), 1)
        self.assertEqual(run.error, '')
        repair = data_of(model.call_args_list[1].args[0])
        self.assertIn('일치하지 않습니다', repair['validation_error'])
        self.assertIn('문서에 없는 인용', json.loads(repair['rejected_output'])['items'][0]['citation']['quote'])
        # The repair call keeps why it was needed, so repairs can be counted by cause later.
        self.assertIn('일치하지 않습니다', next(call for call in run.calls if call['purpose'] == 'repair')['reason'])
        with patch('server.integrations.transport.call', return_value=response(wrong)) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
            self.assertEqual(model.call_count, 2)
        run.refresh_from_db()
        self.assertEqual(len(run.steps), 1)
        self.assertTrue(run.error)

    def test_incomplete_response_is_not_repaired(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        with patch('server.integrations.transport.call', return_value={'status': 'incomplete'}) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
            self.assertEqual(model.call_count, 1)

    def test_issues_may_not_be_empty(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        with patch('server.integrations.transport.call', return_value=response({'summary': '없음', 'items': [], 'clauses': CLAUSES, 'excluded': []})):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertEqual(len(run.steps), 0)
        self.assertIn('하나 이상', run.error)

    def test_opening_statement_is_labelled_apart_from_replies(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '1'})
        self.run_steps(run, 4)
        page = self.client.get(f'/reviews/{run.pk}/?page=review')
        self.assertContains(page, '<strong>상대 주장</strong>', count=2)
        self.assertContains(page, '<strong>쟁점</strong>', count=1)

    def test_server_links_the_assigned_issue_and_claims_the_model_left_out(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 1)
        def reply(target_ids):
            item = {**ITEMS['debate'], 'citation': CITATION, 'target_ids': target_ids}
            return lambda payload, key: report_response(payload, key) if stage_of(payload) == 'moderator' else response({'summary': 's', 'items': [item]})
        # The opener forgot its issue, the second speaker the claim, the third the earlier reply: no repair call, no stop.
        for target_ids, expected in (([], ['s1-i1']), (['s1-i1'], ['s1-i1', 's2-i1']), (['s2-i1'], ['s1-i1', 's2-i1', 's3-i1'])):
            model, _ = self.run_steps(run, 1, reply(target_ids))
            run.refresh_from_db()
            self.assertEqual(run.error, '')
            self.assertNotIn('repair', [call.get('purpose') for call in run.calls[-model.call_count:]])
            self.assertEqual(run.steps[-1]['result']['items'][0]['target_ids'], expected)

    def test_hanzi_slip_goes_back_for_repair(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        slip = {**ITEMS['issues'], 'citation': CITATION, 'reason': '비용을 누가承担할지 없다'}
        fixed = {**slip, 'reason': '비용을 누가 부담할지 없다'}
        with patch('server.integrations.transport.call', side_effect=[response({'summary': 's', 'items': [item], 'clauses': CLAUSES, 'excluded': []}) for item in (slip, fixed)]) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertEqual(model.call_count, 2)
        self.assertEqual(run.steps[0]['result']['items'][0]['reason'], '비용을 누가 부담할지 없다')

    def test_hanzi_from_the_document_is_allowed(self):
        pages = ['임차인은 月貰를 지원받는다.']
        item = {**ITEMS['issues'], 'reason': '月貰 기준이 없다', 'citation': {'page': 1, 'quote': '임차인은 月貰를 지원받는다.'}}
        validate_report(pages, {'summary': 's', 'items': [item]}, 'issues', [])

    def test_issue_cards_show_one_line_per_role_instead_of_a_chat(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '1'})
        self.run_steps(run, 1)
        page = self.client.get(f'/reviews/{run.pk}/?page=discussion')
        self.assertNotContains(page, 'class="chat-room"')
        self.assertContains(page, '<article class="issue-card" id="s1-i1" data-seg="stances">')
        # On phones each card shows one part at a time behind tabs, and the cards go sideways with the issue tabs above.
        self.assertContains(page, '<button type="button" role="tab" data-seg-to="basis" aria-selected="false">근거 조항</button>')
        self.assertContains(page, '<ul class="issue-positions seats" data-panel="stances">')
        self.assertContains(page, '<div class="issue-grid pager">')
        for index, name in enumerate(['임차인', '임대인', '지자체']):
            self.assertContains(page, f'<strong>{name}</strong>')
            self.assertContains(page, f'역할 {index}의 한 줄 입장')
        self.assertContains(page, '<strong>임대인</strong><span class="self-tag">내 입장</span>')

    def test_every_role_needs_exactly_one_position(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        for wrong in (positions(2), positions(3) + positions(1), [{'role': 3, 'stance': 's'}] + positions(2)):
            with self.subTest(wrong=wrong), patch('server.integrations.transport.call',
                                                  return_value=response({'summary': 's', 'items': [{**ITEMS['issues'], 'positions': wrong, 'citation': CITATION}], 'clauses': CLAUSES, 'excluded': []})):
                self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
                run.refresh_from_db()
                self.assertEqual(run.steps, [])
                self.assertIn('한 줄씩', run.error)

    def test_debate_shows_the_current_issue_and_where_it_changes(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        headers = {'HTTP_ACCEPT': 'application/json'}
        self.run_steps(run, 1, two_issues)
        self.assertIn('쟁점 01 · 지원 대상 기준', self.client.get(f'/reviews/{run.pk}/status/', **headers).json()['current_issue_html'])
        _, results = self.run_steps(run, 3, two_issues, **headers)
        self.assertIn('쟁점 01 · 지원 대상 기준', results[-1].json()['current_issue_html'])  # Still open until the moderator closes it.
        _, results = self.run_steps(run, 1, two_issues, **headers)
        self.assertIn('지금 토론 중인 쟁점', results[-1].json()['current_issue_html'])
        self.assertIn('쟁점 02 · 다른 쟁점 2', results[-1].json()['current_issue_html'])  # Shown before its first statement arrives.
        self.run_steps(run, 1, two_issues)
        review = self.client.get(f'/reviews/{run.pk}/?page=review')
        self.assertContains(review, 'id="s2-divider"')
        self.assertContains(review, 'id="s6-divider"')
        for same_issue in (3, 4, 5):
            self.assertNotContains(review, f'id="s{same_issue}-divider"')
        self.assertContains(review, 'id="new-issues-section" hidden')
        self.run_to_end(run, two_issues)
        self.assertIn('토론을 마쳤어요', self.client.get(f'/reviews/{run.pk}/status/', **headers).json()['current_issue_html'])

    def test_runs_from_before_the_note_tool_still_list_their_added_issues(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 3)
        run.refresh_from_db()
        new = {**ISSUE, 'issue': '새로 부딪힌 조항', 'contested': '새 쟁점의 입장 차이', 'citation': CITATION}
        run.steps[2]['moderator']['new_issues'] = [new]
        run.save()
        review = self.client.get(f'/reviews/{run.pk}/?page=review').content.decode()
        panel = review.split('id="new-issues-section"')[1]
        self.assertIn('<article class="issue-card" id="s3-n1">', panel)
        self.assertIn('새 쟁점의 입장 차이', panel)
    def test_malformed_output_is_rejected(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        good = {'summary': 's', 'items': [{**ITEMS['issues'], 'citation': CITATION}], 'clauses': CLAUSES, 'excluded': ['x']}
        bad = [dict(good, items='invalid'), dict(good, extra='unexpected')]
        for field, value in [('signal', '기타'), ('priority', '긴급')]:
            bad.append(dict(good, items=[{**good['items'][0], field: value}]))
        for result in bad:
            with self.subTest(result=result), patch('server.integrations.transport.call', return_value=response(result)):
                self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
                run.refresh_from_db()
                self.assertEqual(run.steps, [])
                self.assertTrue(run.error)

    def test_quote_rules(self):
        check_quote(['제1조 "학생"은 신고한다'], {'page': 1, 'quote': '제1조 “학생”은 신고한다'})
        for quote in ['은', '임차인', '위약금은 10억 원이다.', '임차인은 ... 지원받는다.']:
            with self.subTest(quote=quote), self.assertRaises(ValueError):
                check_quote([TEXT], {'page': 1, 'quote': quote})
        with self.assertRaises(ValueError):
            check_quote([TEXT], {'page': 2, 'quote': TEXT})

    def test_model_page_is_aligned_to_the_quote_but_user_page_is_not(self):
        printed = dict(ANALYSIS, roles=[{**role(name), 'citation': {'page': 12, 'quote': CITATION['quote']}} for name in ('임차인', '임대인')])
        with patch('server.integrations.transport.call', return_value=response(printed)) as model:
            self.client.post('/', {'text': TEXT})
            self.assertEqual(model.call_count, 1)
        run = ReviewRun.objects.latest('id')
        self.assertEqual(run.analysis['roles'][0]['citation']['page'], 1)
        fake = deepcopy(printed)
        fake['roles'][0]['citation']['quote'] = '문서에 없는 인용입니다'
        with patch('server.integrations.transport.call', return_value=response(fake)):
            page = self.client.post('/', {'text': TEXT}, follow=True)
        self.assertContains(page, '문서 분석 재시도')

    def test_quote_on_a_different_page_moves_the_citation(self):
        pages = ['첫 쪽의 내용입니다.', '둘째 쪽의 인용 문구입니다.']
        citations = [{'page': 1, 'quote': '둘째 쪽의 인용 문구입니다.'}, {'page': 1, 'quote': '어디에도 없는 문구입니다.'}]
        align_citations(pages, citations)
        self.assertEqual([citation['page'] for citation in citations], [2, 1])

    def test_quote_survives_punctuation_variants_and_invisible_characters(self):
        pages = ['주거‧결혼∙교육․창업 지원\uf000 기간：3개월∼6개월\x00 포함 접근･활용']
        check_quote(pages, {'page': 1, 'quote': '주거·결혼·교육·창업 지원 기간: 3개월~6개월 포함 접근·활용'})
        with self.assertRaises(ValueError):
            check_quote(pages, {'page': 1, 'quote': '주거·결혼·교육·창업 지급 기간'})

    def test_corrupt_pdf_shows_error(self):
        page = self.client.post('/', {'document': SimpleUploadedFile('a.pdf', b'not a pdf')})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'PDF를 읽을 수 없습니다')

    def test_empty_chat_choices_raise_handled_error(self):
        class Body:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return b'{"choices": []}'
        payload = {'model': 'm', 'instructions': 'i', 'input': 'x', 'max_output_tokens': 1,
                   'text': {'format': {'name': 'r', 'strict': True, 'schema': {}}}}
        with patch('server.integrations.transport.provider', return_value=('https://x', 'chat_completions')), \
                patch('server.integrations.transport.urlopen', return_value=Body()):
            with self.assertRaises(ValueError):
                transport.call(payload, 'k')

    def test_other_session_cannot_read_or_advance(self):
        run = self.completed_run()
        other = Client()
        self.assertEqual(other.get(f'/reviews/{run.pk}/').status_code, 404)
        self.assertEqual(other.post(f'/reviews/{run.pk}/step/', {'cursor': '0'}).status_code, 404)

    def test_failed_step_retries_without_losing_progress(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '2'})
        with patch('server.integrations.transport.call', side_effect=TimeoutError('timeout')):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertEqual(run.steps, [])
        self.assertTrue(run.error)
        self.run_steps(run, 1)
        run.refresh_from_db()
        self.assertEqual(len(run.steps), 1)
        self.assertEqual(run.error, '')

    def test_role_choice_keeps_the_extracted_roles(self):
        run = self.create_run()
        page = self.client.get(f'/reviews/{run.pk}/')
        self.assertNotContains(page, 'name="name_0"')
        self.assertNotContains(page, '왜 이 역할인가요?')
        form = {'role': '0', 'name_0': '변경 시도'}
        self.assertEqual(self.client.post(f'/reviews/{run.pk}/select/', form).status_code, 302)
        run.refresh_from_db()
        self.assertEqual(run.analysis, ANALYSIS)
        self.assertEqual(run.selected_role, 0)
        self.assertEqual(Client().post(f'/reviews/{run.pk}/select/', {'role': '0'}).status_code, 404)

    def test_third_role_cannot_be_selected_when_two_exist(self):
        run = self.create_run(TWO_ROLES)
        self.assertEqual(self.client.post(f'/reviews/{run.pk}/select/', {'role': '2'}).status_code, 400)

    def test_json_progress_runs_all_steps_and_rejects_stale_cursor(self):
        run = self.create_run()
        selected = self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.assertEqual(selected.url, f'/reviews/{run.pk}/?start=1')
        headers = {'HTTP_ACCEPT': 'application/json'}
        initial = self.client.get(f'/reviews/{run.pk}/status/', **headers)
        self.assertEqual(initial['Cache-Control'], 'no-store')
        self.assertEqual(initial.json()['next_label'], '쟁점 정리')
        self.assertEqual(initial.json()['next_phase'], 'discussion')
        with patch('server.integrations.transport.call', side_effect=report_response) as model:
            cursor = 0
            for _ in range(6):
                result = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(cursor)}, **headers)
                self.assertEqual(result.status_code, 200)
                self.assertGreater(result.json()['cursor'], cursor)
                stale = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(cursor)}, **headers)
                self.assertEqual(stale.status_code, 409)
                cursor = result.json()['cursor']
            finished = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(cursor)}, **headers)
            self.assertTrue(finished.json()['complete'])
            self.assertIsNone(finished.json()['next_phase'])
            self.assertEqual(model.call_count, 8)
        self.assertIn('내게 미치는 영향', finished.json()['steps_html'])
        self.assertIn('입장 차이 내용', finished.json()['issues_html'])

    def test_json_failure_retains_checkpoint_until_explicit_retry(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        headers = {'HTTP_ACCEPT': 'application/json'}
        self.run_steps(run, 1, **headers)
        with patch('server.integrations.transport.call', side_effect=TimeoutError('timeout')):
            failed = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'}, **headers)
        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.json()['cursor'], 1)
        self.assertEqual(failed.json()['error'], 'timeout')
        self.assertIn('지원 대상', failed.json()['issues_html'])
        stale = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'}, **headers)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()['error'], 'timeout')
        with patch('server.integrations.transport.call', side_effect=report_response):
            retried = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'}, **headers)
        self.assertEqual(retried.json()['cursor'], 2)
        self.assertEqual(retried.json()['error'], '')

    def test_json_progress_ownership_selection_and_csrf(self):
        run = self.create_run()
        headers = {'HTTP_ACCEPT': 'application/json'}
        self.assertEqual(Client().get(f'/reviews/{run.pk}/status/', **headers).status_code, 404)
        self.assertEqual(self.client.post(f'/reviews/{run.pk}/status/', **headers).status_code, 405)
        with patch('server.integrations.transport.call') as model:
            unselected = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'}, **headers)
            self.assertEqual(unselected.status_code, 400)
            model.assert_not_called()
        protected = Client(enforce_csrf_checks=True)
        protected.cookies = self.client.cookies
        self.assertEqual(protected.post(f'/reviews/{run.pk}/step/', {'cursor': '0'}, **headers).status_code, 403)

    def test_five_pages_show_their_own_steps(self):
        run = self.completed_run(selected='1')
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=summary'), '역할 선택')
        discussion = self.client.get(f'/reviews/{run.pk}/?page=discussion')
        self.assertContains(discussion, '<h1>쟁점 1개</h1>')
        self.assertContains(discussion, '입장 차이 내용')
        self.assertContains(discussion, '시행일은 자명해 제외했다.')
        self.assertContains(discussion, 'class="issue-card" id="s1-i1"')
        self.assertNotContains(discussion, 'id="s2-i1"')
        review = self.client.get(f'/reviews/{run.pk}/?page=review')
        self.assertContains(review, 'class="chat-message is-self" id="s2-i1"')
        self.assertContains(review, 'class="chat-message" id="s3-i1"')
        self.assertContains(review, 'id="s3-moderator"')
        self.assertContains(review, '<strong>지키려는 것</strong> 지원 대상에서 빠지지 않는 것')
        self.assertContains(review, 'id="s5-empty"')  # The moderator closing the issue.
        self.assertContains(review, 'id="s6-empty"')
        self.assertNotContains(review, 'id="s1-i1"')
        proposal = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertContains(proposal, 'id="s7-i1"')
        self.assertContains(proposal, '내가 확인할 것')
        self.assertContains(proposal, '법률·세무 자문이 아니니')
        self.assertNotContains(proposal, '이렇게 바꿔보세요')
        self.assertNotContains(proposal, 'id="s2-i1"')

    def test_roles_get_faces_that_suit_their_kind(self):
        from .avatars import POOLS, kind_of
        hint = {'age_min': 19, 'age_max': 39, 'keywords': ['월세']}
        for name, kind in {'고용노동부': 'official', '지자체': 'official', 'Local government': 'official', '청년 구직자': 'youth', '임차인': 'citizen'}.items():
            self.assertEqual(kind_of({'name': name, 'persona_hint': hint}), kind, name)
        self.assertEqual(kind_of({'name': '담당자', 'persona_hint': {'keywords': ['공무원']}}), 'official')
        self.assertEqual(kind_of({'name': '세입자', 'persona_hint': {'age_max': 29, 'keywords': []}}), 'youth')
        self.assertEqual(kind_of({'name': '세입자', 'persona': {'age_group': '20대 후반', 'occupation': '카페 직원'}}), 'youth')
        self.assertEqual(kind_of({'name': '세입자', 'persona': {'age_group': '40대', 'occupation': '카페 직원'}}), 'citizen')
        self.assertEqual(kind_of({'name': '담당자', 'persona': {'age_group': '20대 후반', 'occupation': '구청 공무원'}}), 'official')
        self.assertTrue(all(POOLS.values()))  # Every kind has faces to pick from.

    def test_a_run_keeps_its_faces_on_every_page(self):
        from .avatars import cast_for
        run = self.completed_run()
        faces = cast_for(run)
        self.assertEqual(faces, cast_for(run))
        self.assertEqual(len(set(faces)), 3)  # Two roles of the same kind still get different faces.
        for url in faces:
            self.assertTrue((settings.BASE_DIR / 'server' / 'static' / url.removeprefix('/static/')).exists(), url)
        for page in ('summary', 'discussion', 'proposal'):
            shown = set(re.findall(r'/static/avatars/[\w/.-]+\.svg', self.client.get(f'/reviews/{run.pk}/?page={page}').content.decode()))
            self.assertTrue(shown and shown <= set(faces), page)

    def test_caution_chip_explains_what_to_watch(self):
        run = self.completed_run()
        item = run.steps[-1]['result']['items'][0]
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertContains(page, f'aria-describedby="tip-{item["id"]}-priority"')
        self.assertContains(page, '미리 챙겨도 막기 어렵고, 돈·자격·선정 기회를 잃으면 되돌리기 어려워요.')
        self.assertContains(page, f'<em>이 조항에서 주의할 점</em>{item["impact"]}')

    def test_cautions_sort_by_priority_and_carry_it_on_the_card(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 6)
        low, high = [{**ITEMS['final'], 'issue': name, 'priority': level, 'citation': CITATION, 'target_ids': ['s2-i1']}
                     for name, level in [('낮은 조항', '낮음'), ('높은 조항', '높음')]]
        with patch('server.integrations.transport.call', return_value=response({'summary': 's', 'items': [low, high]})):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '6'})
        run.refresh_from_db()
        self.assertEqual([item['issue'] for item in run.steps[-1]['result']['items']], ['높은 조항', '낮은 조항'])
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        # The card's border and number take their colour from this attribute.
        self.assertEqual(re.findall(r'data-phase="proposal" data-priority="(\S+)"', page.content.decode()), ['높음', '낮음'])

    def test_page_three_and_four_keep_their_layout(self):
        run = self.completed_run()
        markers = {'discussion': ('class="me-chip"', 'id="issue-cards"', 'class="run-controls"'),
                   'review': ('class="me-chip"', 'class="chat-room"', 'class="chat-header"', 'id="current-issue"', 'class="run-controls"')}
        for page, expected in markers.items():
            html = self.client.get(f'/reviews/{run.pk}/?page={page}')
            for marker in expected:
                self.assertContains(html, marker)

    def test_phase_boundaries_and_locked_next_page(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        early = self.client.get(f'/reviews/{run.pk}/?page=review&start=1')
        self.assertNotContains(early, 'id="review-runner"')
        self.assertContains(early, '앞선 검토로 돌아가기')
        self.run_steps(run, 1)
        discussion = self.client.get(f'/reviews/{run.pk}/?page=discussion')
        self.assertNotContains(discussion, 'id="review-runner"')
        self.assertContains(discussion, '쟁점 토론 보기')
        review = self.client.get(f'/reviews/{run.pk}/?page=review')
        self.assertContains(review, 'id="review-runner"')
        self.assertContains(review, 'data-phase="review"')

    def evidence_item(self, number, title):
        return {'id': f'E{number}', 'source_id': f'doc-{number}', 'page': 1, 'kind': '정책', 'title': title, 'issuer': '과학기술정보통신부',
                'version': '정책브리핑 2026-11-12', 'published_on': '2026-11-12', 'source_url': f'https://www.korea.kr/{number}', 'excerpt': f'{title}의 발췌문'}

    def test_page_five_lists_only_the_documents_the_agents_cited(self):
        run = self.completed_run()
        opening = run.steps[1]  # The user's role opens the issue and cites one of the two documents it was given.
        opening['evidence'] = [self.evidence_item(1, '기초연구사업 시행계획'), self.evidence_item(2, '보기만 한 보도자료')]
        opening['search'] = {'terms': ['기초연구사업'], 'found': 2, 'elapsed_ms': 1}
        opening['result']['items'][0]['evidence'] = [{'id': 'E1', 'finding': '신진연구자 지원이 늘었다'}]
        run.steps[-1]['evidence'] = [self.evidence_item(1, '기초연구사업 시행계획')]
        run.steps[-1]['result']['items'][0]['evidence'] = [{'id': 'E1', 'finding': '최종 정리에서 확인한 내용'}]
        run.save()
        self.assertEqual([(doc['source_id'], [cite['label'] for cite in doc['cites']]) for doc in evidence(run)],
                         [('doc-1', ['쟁점 토론 · 임차인', '주의 조항 정리'])])
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        for shown in ('에이전트가 참고한 서버 자료', '기초연구사업 시행계획', '신진연구자 지원이 늘었다', '최종 정리에서 확인한 내용', 'https://www.korea.kr/1'):
            self.assertContains(page, shown)
        self.assertContains(page, '기초연구사업 시행계획의 발췌문', count=2)  # Once in the list, once in the caution card.
        for hidden in ('보기만 한 보도자료', '찾지 못했어요', '자료 조회', '찾아봤지만', '검수를 통과한', '검색 결과 목록을 저장하기 전', '의견서'):
            self.assertNotContains(page, hidden)
        self.assertNotContains(self.client.get(f'/reviews/{run.pk}/?page=review'), '다른 자료에서 확인한 내용')
        self.assertEqual(self.client.get(f'/reviews/{run.pk}/feedback/0/').status_code, 404)

    def test_page_five_has_no_panel_without_cited_sources(self):
        run = self.completed_run()
        self.assertNotContains(self.client.get(f'/reviews/{run.pk}/?page=proposal'), 'id="evidence"')
        run.steps[1]['evidence'] = [self.evidence_item(1, '보기만 한 보도자료')]
        run.steps[1]['search'] = {'terms': ['기초연구사업'], 'found': 1, 'elapsed_ms': 1}
        run.save()
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertNotContains(page, 'id="evidence"')
        self.assertNotContains(page, '보기만 한 보도자료')

    def baseline_replies(self, text='단일 답변'):
        # One call: the single prompt answers straight into the caution fields.
        return [response({'items': [baseline_item(text)]})]

    def test_baseline_asks_once_for_the_caution_fields(self):
        run = self.completed_run(selected='1')
        with patch('server.integrations.transport.call', side_effect=self.baseline_replies()) as model:
            self.client.post(f'/reviews/{run.pk}/compare/run/')
            self.client.post(f'/reviews/{run.pk}/compare/run/')
            self.assertEqual(model.call_count, 1)
        payload = model.call_args.args[0]
        count = len(run.steps[-1]['result']['items'])
        self.assertIn(f'나는 임대인인데, 나한테 불리한 조항 {count}개 찾아줘.', payload['instructions'])
        self.assertIn(f'항목은 꼭 {count}개를 만든다.', payload['instructions'])
        self.assertEqual(payload['text']['format']['schema'], BASELINE_ITEMS)
        self.assertNotIn('tools', payload)
        self.assertEqual(data_of(payload), {'pages': [{'page': 1, 'text': TEXT}]})  # The document alone: no roles, debate or sources.
        run.refresh_from_db()
        self.assertEqual(run.baseline_items, [baseline_item('단일 답변')])
        self.assertEqual(json.loads(run.baseline), {'items': [baseline_item('단일 답변')]})  # The answer is kept as the model wrote it.
        self.assertIn(run.evaluation['pipeline'], ('A', 'B'))
        self.assertEqual([(call['stage'], call['purpose']) for call in run.calls[-1:]], [('baseline', 'model')])

    def test_both_sides_share_one_layout(self):
        run = self.completed_run()
        run.steps[-1]['result']['items'][0]['sources'] = [{'source_id': 'seoul-rent', 'page': 1, 'quote': '자료의 인용문', 'finding': '자료에서 확인한 내용',
                                                            'kind': '정책', 'title': '다른 공고', 'issuer': '기관', 'version': '1회차', 'source_url': ''}]
        run.save()
        with patch('server.integrations.transport.call', side_effect=self.baseline_replies()):
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        sides = page.content.decode().split('<div class="compare-side')[1:]
        sides[-1] = sides[-1].split('compare-form')[0]
        self.assertEqual(len(sides), 2)
        for side in sides:
            self.assertEqual(side.count('<article class="compare-card">'), 1)
            for label in ('1쪽', '해당 조항', '갈리는 표현', '내 해석', '지자체의 해석', '내게 미치는 영향', '내가 확인할 것', '담당 기관에 물어볼 질문', '불확실한 부분'):
                self.assertIn(label, side)
            self.assertNotIn('자료에서 확인한 내용', side)  # Only PolicyLens has server sources, so they would give its side away.

    def test_baseline_gives_as_many_items_as_policylens(self):
        run = self.completed_run()
        count = len(run.steps[-1]['result']['items'])
        # Too few is refused and can be made again; extra items are cut from the end, where the least important come.
        with patch('server.integrations.transport.call', return_value=response({'items': [baseline_item('하나')] * (count - 1)})):
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        if count > 1:
            self.assertContains(page, f'{count}개보다 적게')
        many = [baseline_item(f'항목 {n}') for n in range(count + 2)]
        with patch('server.integrations.transport.call', return_value=response({'items': many})):
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        run.refresh_from_db()
        self.assertEqual(run.baseline_items, many[:count])
        self.assertEqual(page.content.decode().count('<article class="compare-card">'), 2 * count)

    def test_baseline_waits_for_completed_review(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.assertEqual(self.client.get(f'/reviews/{run.pk}/compare/').status_code, 302)
        with patch('server.integrations.transport.call') as model:
            self.client.post(f'/reviews/{run.pk}/compare/run/')
            model.assert_not_called()

    def test_baseline_failure_is_retryable(self):
        run = self.completed_run()
        with patch('server.integrations.transport.call', side_effect=TimeoutError('timeout')):
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        self.assertContains(page, 'timeout')
        self.assertContains(page, '비교 결과 만들기')
        # An answer missing fields would leave holes in one side, so it is refused and can be made again.
        with patch('server.integrations.transport.call', return_value=response({'items': [{'issue': '빠진 칸'}]})):
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        self.assertContains(page, '응답의 필수 필드')
        self.assertContains(page, '비교 결과 만들기')
        run.refresh_from_db()
        self.assertEqual((run.baseline, run.baseline_items), ('', []))
        with patch('server.integrations.transport.call', side_effect=self.baseline_replies()):
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        self.assertContains(page, '단일 답변')

    def test_sides_stay_blind_until_rated_and_rating_is_final(self):
        run = self.completed_run()
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=proposal'), '두 결과 비교하기')
        for side in 'AB':
            with self.subTest(side=side):
                run.baseline, run.evaluation = '', {}
                run.save()
                with patch('server.integrations.transport.call', side_effect=self.baseline_replies()), \
                        patch('server.agents.runner.random.choice', return_value=side):
                    page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
                self.assertNotContains(page, '<span class="tag">PolicyLens</span>')
                self.assertNotContains(page, '<span class="tag">단일 프롬프트</span>')
                html = page.content.decode()
                self.assertEqual(html.index('단일 답변') < html.index('결정 전 확인 필요'), side == 'B')
        self.assertEqual(self.client.post(f'/reviews/{run.pk}/compare/rate/', {'preferred': 'C'}).status_code, 400)
        page = self.client.post(f'/reviews/{run.pk}/compare/rate/', {'preferred': 'A', 'note': '이유'}, follow=True)
        self.assertContains(page, '<span class="tag">PolicyLens</span>')
        self.client.post(f'/reviews/{run.pk}/compare/rate/', {'preferred': 'B'})
        run.refresh_from_db()
        self.assertEqual((run.evaluation['preferred'], run.evaluation['note']), ('A', '이유'))

    def test_compare_hides_markdown_marks_without_touching_the_stored_answer(self):
        self.assertEqual(plain_text('## 제목\n\n\n\n**굵게** `코드`\n---\n> 인용\n| 가 | 나 |\n|---|---|\n| 1 | 2 |\n- 항목 -5%'),
                         '제목\n\n굵게 코드\n인용\n가 / 나\n1 / 2\n- 항목 -5%')
        run = self.completed_run()
        run.baseline, run.evaluation = '## 단일 **답변**', {'pipeline': 'A'}
        run.save()
        page = self.client.get(f'/reviews/{run.pk}/compare/')
        self.assertContains(page, '단일 답변')
        self.assertNotContains(page, '## 단일')
        run.refresh_from_db()
        self.assertEqual(run.baseline, '## 단일 **답변**')

    def test_upload_is_named_after_its_file(self):
        def title_of(**form):
            with patch('server.integrations.transport.call', side_effect=report_response):
                self.client.post('/', form)
            return ReviewRun.objects.latest('pk').title
        upload = lambda: SimpleUploadedFile('대학_AI_가이드라인.txt', '본문 내용'.encode())
        self.assertEqual(title_of(document=upload()), '대학 AI 가이드라인')
        self.assertEqual(title_of(text='본문 내용'), '정책 검토')
        self.assertNotContains(self.client.get('/'), 'name="title"')

    def test_cautions_set_my_reading_against_another_roles(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '1'})
        model, _ = self.run_steps(run, 7)
        final = model.call_args_list[-1].args[0]
        self.assertEqual(final['text']['format']['schema']['properties']['items']['items']['properties']['other_role']['enum'], ['임차인', '지자체'])
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertContains(page, '갈리는 표현</span> <strong>“월세를 지원받는다”</strong>')
        self.assertContains(page, '내 해석')
        self.assertContains(page, '지자체의 해석')
        self.assertContains(page, '지자체는 재량으로 대상을 정할 수 있다고 읽는다')
        run.refresh_from_db()
        item = compare_items(run.steps[-1]['result']['items'])[0]
        self.assertEqual((item['phrase'], item['my_reading'], item['other_role']), ('월세를 지원받는다', '기준이 없으면 탈락할 수 있다고 읽는다', '지자체'))

    def test_disputed_phrase_is_cut_back_to_the_quoted_clause(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 6)
        result = response({'summary': 's', 'items': [{**ITEMS['final'], 'phrase': '월세를 꼭 지원받는다', 'citation': CITATION, 'target_ids': ['s2-i1']}]})
        with patch('server.integrations.transport.call', return_value=result) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '6'})
        run.refresh_from_db()
        self.assertEqual((run.error, model.call_count), ('', 1))  # The server fixes the phrase; no repair round.
        self.assertEqual(run.steps[-1]['result']['items'][0]['phrase'], '지원받는다')

    def test_only_debate_statements_reason_at_low_effort(self):
        payloads = []
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_to_end(run, reply=lambda payload, key: payloads.append(payload) or report_response(payload, key))
        debate = [p for p in payloads if run.prompts['debate'] in p['instructions']]
        self.assertTrue(debate)
        self.assertTrue(all(p['reasoning'] == {'effort': 'low'} for p in debate))
        self.assertFalse(any('reasoning' in p for p in payloads if p not in debate))

    def test_chat_mode_sends_the_reasoning_effort(self):
        class Body:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return b'{"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]}'
        with patch('server.integrations.transport.provider', return_value=('https://x', 'chat_completions')), \
                patch('server.integrations.transport.urlopen', return_value=Body()) as opened:
            transport.call({'model': 'm', 'instructions': 'i', 'input': 'x', 'max_output_tokens': 1, 'reasoning': {'effort': 'low'}}, 'k')
        self.assertEqual(json.loads(opened.call_args.args[0].data)['reasoning_effort'], 'low')

    def test_nul_in_document_text_is_dropped_before_saving(self):
        with patch('server.integrations.transport.call', side_effect=report_response):
            self.client.post('/', {'text': '본문\x00 내용'})
        self.assertEqual(ReviewRun.objects.latest('pk').pages, ['본문 내용'])

    def test_caution_tags_carry_their_priority_for_styling(self):
        run = self.completed_run()
        priority = run.steps[-1]['result']['items'][0]['priority']
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertContains(page, f'class="tag" data-priority="{priority}"')

    def test_final_page_explains_page_numbers(self):
        run = self.completed_run()
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertContains(page, '쪽 번호는 파일의 쪽 순서')
        self.assertNotContains(page, '문서만 보고')

    def test_compare_requires_owner_and_post(self):
        run = self.completed_run()
        with patch('server.integrations.transport.call', side_effect=self.baseline_replies()):
            self.client.post(f'/reviews/{run.pk}/compare/run/')
        other = Client()
        self.assertEqual(other.get(f'/reviews/{run.pk}/compare/').status_code, 404)
        self.assertEqual(other.post(f'/reviews/{run.pk}/compare/run/').status_code, 404)
        self.assertEqual(other.post(f'/reviews/{run.pk}/compare/rate/', {'preferred': 'A'}).status_code, 404)
        self.assertEqual(self.client.get(f'/reviews/{run.pk}/compare/rate/').status_code, 405)

    def test_chat_mode_omits_response_format_for_plain_text(self):
        class Body:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return b'{"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]}'
        with patch('server.integrations.transport.provider', return_value=('https://x', 'chat_completions')), \
                patch('server.integrations.transport.urlopen', return_value=Body()) as opened:
            transport.call({'model': 'm', 'instructions': 'i', 'input': 'x', 'max_output_tokens': 1}, 'k')
        self.assertNotIn('response_format', json.loads(opened.call_args.args[0].data))

    def test_document_html_is_escaped(self):
        with patch('server.integrations.transport.call', return_value=response(ANALYSIS)):
            self.client.post('/', {'text': TEXT + '<script>alert(1)</script>'})
        run = ReviewRun.objects.latest('id')
        page = self.client.get(f'/reviews/{run.pk}/')
        self.assertContains(page, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotContains(page, '<script>alert(1)</script>')

    # Server data: agents look things up beyond the uploaded document.

    def add_source(self, doc_id='seoul-rent', kind='policy', pages=('국토부 청년월세 수 혜 자 는 중복 지원을 받을 수 없다.',), title='국토부 청년월세 공고', published_on=None):
        return Source.objects.create(doc_id=doc_id, kind=kind, title=title, issuer='국토교통부', version='2026년 1회차', published_on=published_on,
                                     source_url='https://example.go.kr/1', pages=list(pages), search_text=compact(' '.join([title, '국토교통부', *pages])))

    def test_replace_chunks_rebuilds_rows(self):
        source = self.add_source(pages=['가' * 300])
        first = replace_chunks(source)
        self.assertEqual(first, 2)
        self.assertEqual(replace_chunks(source), first)
        self.assertEqual(source.chunks.count(), first)

    def test_only_youth_news_is_chunked(self):
        news = self.add_source('briefing-1', pages=['농가 소득이 늘었다. ' * 10], title='단감 수출 증가')
        self.assertEqual((replace_chunks(news), news.chunks.count()), (0, 0))

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_chunk_has_vector_column(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT udt_name FROM information_schema.columns WHERE table_name = 'server_chunk' AND column_name = 'embedding'")
            self.assertEqual(cursor.fetchone(), ('halfvec',))

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_fill_missing_embeds_each_empty_chunk_once(self):
        replace_chunks(self.add_source(pages=['가' * 400]))
        with patch('server.agents.tools.embedding.encode', side_effect=lambda texts: numpy.ones((len(texts), 768), dtype=numpy.float32) / 768 ** 0.5):
            self.assertEqual((fill_missing(), fill_missing()), (3, 0))

    @staticmethod
    def fake_encode(texts):
        # One axis per topic: 월세 texts match each other exactly and nothing else.
        vectors = numpy.zeros((len(texts), 768), dtype=numpy.float32)
        for row, text in enumerate(texts):
            vectors[row, 0 if '월세' in text else 1 if '농업' in text else 2] = 1
        return vectors

    def vector_related(self, upload, issue, *sources, as_of=None, terms=()):
        with patch('server.agents.tools.embedding.encode', side_effect=self.fake_encode), \
                patch('server.agents.tools.embedding.enabled', return_value=True), patch('server.agents.tools.embedding.loaded', return_value=True):
            for source in sources:
                replace_chunks(source)
            fill_missing()
            return related(upload, list(terms), as_of, 1, issue=issue)

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_ranks_by_meaning(self):
        rent = self.add_source('rent', pages=['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 3], title='청년 월세 공고')
        farm = self.add_source('farm', pages=['농업기계 임대 사업의 신청 방법을 안내합니다. ' * 3], title='농업기계 임대 공고')
        found = self.vector_related([TEXT], '월세 지원 기준', rent, farm)
        self.assertEqual([(e['id'], e['source_id'], e['page']) for e in found], [('E1', 'rent', 1)])
        self.assertEqual(set(found[0]), {'id', 'source_id', 'page', 'kind', 'title', 'issuer', 'version', 'published_on', 'source_url', 'excerpt', 'edition'})
        self.assertTrue(found[0]['excerpt'].startswith('청년 월세 지원'))

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_returns_nothing_below_threshold(self):
        farm = self.add_source('farm', pages=['농업기계 임대 사업의 신청 방법을 안내합니다. ' * 3], title='농업기계 임대 공고')
        self.assertEqual(self.vector_related([TEXT], '월세 지원 기준', farm), [])

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_skips_uploaded_document(self):
        upload = ['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 3]
        same = self.add_source('same', pages=upload, title='서울 청년 월세 공고문')
        self.assertEqual(self.vector_related(upload, '월세 지원 기준', same), [])

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_respects_as_of(self):
        page = ['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 3]
        sources = [self.add_source('before', pages=page, title='월세 공고 하나', published_on='2026-01-01'),
                   self.add_source('after', pages=page, title='월세 공고 둘', published_on='2026-09-01'),
                   self.add_source('opinion', kind='opinion', pages=page, title='월세 의견', published_on='2026-01-01')]
        found = self.vector_related([TEXT], '월세 지원 기준', *sources, as_of=datetime.date(2026, 4, 30))
        self.assertEqual([e['source_id'] for e in found], ['before'])

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_one_excerpt_per_source_with_its_next_chunk(self):
        long = self.add_source('long', pages=['\n\n'.join(f'{n}번째 월세 지원 문단입니다. ' * 5 for n in range(1, 4))], title='청년 월세 안내')
        found = self.vector_related([TEXT], '월세 지원 기준', long)
        self.assertEqual(len(found), 1)
        self.assertLessEqual(len(found[0]['excerpt']), 400)
        self.assertIn('2번째', found[0]['excerpt'])

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_keeps_one_news_per_title(self):
        page = ['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 3]
        first = self.add_source('briefing-1', pages=page, title='청년 월세 지원 확대 발표')
        second = self.add_source('briefing-2', pages=[page[0] + '부처 배포.'], title='청년 월세 지원 확대 발표')
        self.assertEqual(len(self.vector_related([TEXT], '월세 지원 기준', first, second)), 1)

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_long_document_does_not_crowd_out_others(self):
        # Forty chunks of one long source would fill the 30 candidates if sources were deduplicated after the query.
        long = self.add_source('long', pages=['\n\n'.join(['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 5] * 40)], title='긴 월세 시행계획')
        other = self.add_source('other', pages=['다른 공고의 청년 월세 지원 대상과 지급 기준입니다. ' * 3], title='다른 월세 공고')
        exact = self.fake_encode
        def encode(texts):
            # The other source scores 0.96, below the long one's 1.0: forty exact chunks would take every candidate first.
            vectors = exact(texts)
            vectors[[row for row, text in enumerate(texts) if '다른' in text], 3] = 0.3
            return vectors / numpy.linalg.norm(vectors, axis=1, keepdims=True)
        self.fake_encode = encode
        self.assertGreaterEqual(len(split(long.pages)), 40)
        self.assertEqual({e['source_id'] for e in self.vector_related([TEXT], '월세 지원 기준', long, other)}, {'long', 'other'})
        self.assertEqual([e['source_id'] for e in self.vector_related(long.pages, '월세 지원 기준')], ['other'])

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_vector_ranks_a_title_term_first(self):
        # Words find the programme, meaning finds the clause: a search term in the title outweighs a slightly closer text.
        near = self.add_source('near', pages=['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 3], title='다른 월세 공고')
        titled = self.add_source('titled', pages=['수당 월세 지원 대상과 지급 기준을 안내합니다. ' * 3], title='청년수당 참여자 모집')
        exact = self.fake_encode
        def encode(texts):
            vectors = exact(texts)
            vectors[[row for row, text in enumerate(texts) if text.startswith('수당')], 3] = 0.3  # similarity 0.96
            return vectors / numpy.linalg.norm(vectors, axis=1, keepdims=True)
        self.fake_encode = encode
        self.assertEqual([e['source_id'] for e in self.vector_related([TEXT], '월세 지원 기준', near, titled)], ['near', 'titled'])
        self.assertEqual([e['source_id'] for e in self.vector_related([TEXT], '월세 지원 기준', terms=['청년 수당'])], ['titled', 'near'])

    def test_other_edition_needs_the_programme_and_its_region(self):
        seoul = compact('서울특별시 공고 제2026-1440호 2026년 서울시 청년월세지원 모집 공고 서울시에서는')
        incheon = compact('[(재)인천테크노파크 공고 제2026-45호] 「2026 청년도전지원사업」 참여자 모집공고 고용노동부와 인천광역시, 인천테크노파크에서는')
        source = lambda title, issuer: Source(doc_id='x', title=title, issuer=issuer, pages=[])
        self.assertTrue(other_edition(source('2025년 서울시 청년월세지원 모집 공고', '서울특별시·서울주택도시개발공사'), seoul))
        self.assertFalse(other_edition(source('청년월세 지원', '국토교통부'), seoul))
        self.assertFalse(other_edition(source('청년도전지원사업', '충청남도 당진시'), incheon))
        self.assertTrue(other_edition(source('청년도전지원사업', '인천광역시'), incheon))
        self.assertFalse(other_edition(source('2025년 서울시 청년월세지원 모집 공고', ''), seoul))

    def test_model_sees_other_edition_flag(self):
        evidence = {'id': 'E1', 'kind': '정책', 'title': 't', 'issuer': 'i', 'published_on': '2025-06-04', 'version': '', 'excerpt': 'e'}
        self.assertEqual(for_model([{**evidence, 'edition': True}])[0]['edition'], 'other_round')
        self.assertNotIn('edition', for_model([evidence, {**evidence, 'edition': False}])[1])

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_puts_word_matches_before_vector_matches(self):
        # Words find the exact term, vectors the same topic in other words; a source both find is listed once.
        page = '기초연구사업 안내 문단입니다. ' * 3
        words = [self.add_source(doc_id, pages=[page], title=f'연구 공고 {doc_id}') for doc_id in ('w1', 'w2')]
        both = self.add_source('both', pages=['기초연구사업과 청년 월세 지원 대상과 지급 기준입니다. ' * 3], title='연구와 월세 공고')
        vectors = [self.add_source(doc_id, pages=['청년 월세 지원 대상과 지급 기준을 안내합니다. ' * 3], title=f'월세 공고 {doc_id}') for doc_id in ('v1', 'v2')]
        found = self.vector_related([TEXT], '월세 지원 기준', *words, both, *vectors, terms=['기초연구사업'])
        self.assertEqual([e['id'] for e in found], ['E1', 'E2', 'E3', 'E4', 'E5'])
        self.assertEqual({e['source_id'] for e in found[:3]}, {'w1', 'w2', 'both'})
        self.assertEqual({e['source_id'] for e in found[3:]}, {'v1', 'v2'})

    @skipUnless(connection.vendor == 'postgresql', 'pgvector')
    def test_related_word_match_opens_at_its_chunk_nearest_the_issue(self):
        # Words find the programme, meaning finds the clause: the search word sits in a long lead, the issue's answer further down.
        lead = '기초연구사업 공고 첫머리입니다. ' * 30
        source = self.add_source('w', pages=[f'{lead}\n\n청년 월세 지원 대상과 지급 기준을 안내합니다. 청년 월세 지원 대상과 지급 기준을 안내합니다.'], title='연구 공고')
        found = self.vector_related([TEXT], '월세 지원 기준', source, terms=['기초연구사업'])
        self.assertEqual([(e['source_id'], e['page']) for e in found], [('w', 1)])
        self.assertIn('청년 월세 지원', found[0]['excerpt'])
        self.assertLessEqual(len(found[0]['excerpt']), 400)

    @skipUnless(connection.vendor == 'postgresql', 'pg_trgm')
    def test_source_text_has_trigram_index(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'server_source_search_trgm'")
            self.assertIn('gin_trgm_ops', cursor.fetchone()[0])

    def test_related_falls_back_while_model_loads(self):
        self.add_source('research', pages=['기초연구사업 청년 지원 기준'], title='기초연구사업 시행계획 안내')
        with patch('server.agents.tools.embedding.enabled', return_value=True), patch('server.agents.tools.embedding.loaded', return_value=False), \
                patch('server.agents.tools.embedding.encode') as encode:
            found = related([TEXT], ['기초연구사업'], None, 1, issue='연구 지원')
        encode.assert_not_called()
        self.assertEqual([e['source_id'] for e in found], ['research'])

    def test_related_needs_a_rare_term(self):
        # Words every notice shares cannot make a document evidence; one specific word must match.
        for number in range(3):
            self.add_source(f'common-{number}', pages=['청년 지원 기준을 정한다.'], title=f'흔한 공고 {number}')
        self.add_source('research', pages=['기초연구사업 청년 지원 기준'], title='기초연구사업 시행계획 안내')
        self.assertEqual(related([TEXT], ['청년', '지원', '기준'], None, 1), [])
        # The total, one indexed lookup per word, the candidates' titles, and pages only for the one source that can rank: the debate turn waits on this.
        with self.assertNumQueries(6):
            found = related([TEXT], ['기초연구사업', '청년', '지원'], None, 1)
        self.assertEqual([(e['id'], e['source_id']) for e in found], [('E1', 'research')])

    def test_related_matches_each_word_of_a_phrase_term(self):
        # The issues step writes phrases; no source holds '기초연구사업신청보완' whole.
        self.add_source('research', pages=['기초연구사업 신진연구자 지원'], title='연구 공고 안내')
        self.assertEqual([e['source_id'] for e in related([TEXT], ['기초연구사업 신청 보완'], None, 1)], ['research'])

    def test_related_ranks_rarer_terms_first_and_caps_five(self):
        for doc_id, page in [('a1', '신진연구자'), ('a2', '신진연구자'), ('b1', '한국연구재단'), ('b2', '한국연구재단'), ('c1', '연구장비'), ('c2', '연구장비'),
                             ('both', '신진연구자와 한국연구재단'), ('x1', '다른 안내'), ('x2', '다른 안내'), ('x3', '다른 안내')]:
            self.add_source(doc_id, pages=[page], title=f'공고 {doc_id}')
        found = related([TEXT], ['신진연구자', '한국연구재단', '연구장비'], None, 4)
        self.assertEqual((found[0]['source_id'], found[0]['id'], len(found)), ('both', 'E4', 5))

    def test_related_skips_the_uploaded_document_and_its_pdf(self):
        upload = ['청년 기초연구사업 발표\n\n신진연구자 지원을 늘린다.']
        self.add_source('same', pages=upload, title='청년 기초연구사업 발표')
        self.add_source('pdf', pages=['같은 보도자료를 PDF로 옮긴 글. 신진연구자'], title='청년 기초연구사업 발표')
        self.add_source('other', pages=['신진연구자 지원 안내'], title='한국연구재단 공고문 안내')
        self.assertEqual([e['source_id'] for e in related(upload, ['신진연구자'], None, 1)], ['other'])

    def test_related_skips_the_uploaded_notice_when_its_title_has_brackets(self):
        # The PDF writes 2026년「희망두배 청년통장」신규 … while the stored title has no brackets; it is still the reviewed notice.
        upload = ['- 1 -\n서울특별시 공고 제2026-1601호\n2026년「희망두배 청년통장」신규 참여자 모집 공고\n중도해지 안내']
        self.add_source('same', pages=['다른 추출본. 중도해지 안내'], title='2026년 희망두배 청년통장 신규 참여자 모집 공고')
        self.add_source('older', pages=['2025년 중도해지 안내'], title='2025년 희망두배 청년통장 신규 참여자 모집 공고')
        self.assertEqual([e['source_id'] for e in related(upload, ['중도해지'], None, 1)], ['older'])

    def test_related_keeps_programmes_the_first_page_lists(self):
        # A notice's first page names programmes it cannot be combined with; only its opening says what the document is.
        upload = ['희망두배 청년통장 모집 공고\n\n' + '저축 지원 안내. ' * 20 + '중복 참여 불가: 청년일자리도약장려금 지원사업']
        self.add_source('jump', pages=['청년일자리도약장려금 지원사업 신청 안내'], title='청년일자리도약장려금 지원사업')
        self.assertEqual([e['source_id'] for e in related(upload, ['청년일자리도약장려금'], None, 1)], ['jump'])

    def test_word_search_keeps_to_youth_news_like_vector_search(self):
        self.add_source('briefing-1', pages=['단감 수출 기초연구사업 실적'], title='단감 수출 증가')
        self.add_source('briefing-2', pages=['청년 기초연구사업 확대'], title='청년 연구자 지원')
        self.assertEqual([e['source_id'] for e in related([TEXT], ['기초연구사업'], None, 1)], ['briefing-2'])

    def test_related_respects_as_of_and_latin_boundaries(self):
        self.add_source('before', pages=['생성형 AI를 활용하는 지침'], published_on='2026-01-01')
        self.add_source('after', pages=['생성형 AI 지침 개정'], published_on='2026-09-01')
        self.add_source('mail', pages=['문의 help@gmail.com'], published_on='2026-01-01')
        self.add_source('opinion', kind='opinion', pages=['AI 의견'], published_on='2026-01-01')
        self.assertEqual([e['source_id'] for e in related([TEXT], ['AI'], datetime.date(2026, 4, 30), 1)], ['before'])

    def test_related_excerpt_opens_at_the_terms(self):
        self.add_source('long', pages=['첫 쪽 내용', '앞 문장. ' * 100 + '한국연구재단 기초연구사업 공고' + ' 뒤 문장.' * 100], title='연구 공고 안내')
        found = related([TEXT], ['기초연구사업'], None, 1)[0]
        self.assertEqual(found['page'], 2)
        self.assertLessEqual(len(found['excerpt']), 400)
        self.assertIn('기초연구사업', found['excerpt'])
        self.assertEqual({key for key in found}, {'id', 'source_id', 'page', 'kind', 'title', 'issuer', 'version', 'published_on', 'source_url', 'excerpt', 'edition'})

    def test_related_excerpt_opens_at_a_rare_term_not_a_common_one(self):
        # '지원' heads almost every news story; opening there would leave out the clause the rare word names.
        for number in range(4):
            self.add_source(f'common-{number}', pages=['청년 지원 안내'], title=f'흔한 공고 {number}')
        self.add_source('news', pages=['지원 확대 발표. ' + '앞 문장. ' * 100 + '노무제공자 고용보험 확대'], title='일자리 소식')
        found = related([TEXT], ['노무제공자 지원'], None, 1)[0]
        self.assertEqual(found['source_id'], 'news')
        self.assertIn('노무제공자', found['excerpt'])

    def tool_call(self, name, arguments, call_id='c1'):
        return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': call_id, 'name': name, 'arguments': json.dumps(arguments)}]}

    def selected_run(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 1)  # The issues step reads no server data.
        run.refresh_from_db()
        return run

    def role_result(self):
        return response({'summary': 's', 'items': [{**ITEMS['debate'], 'citation': CITATION, 'target_ids': ['s1-i1']}]})

    GOOD_SOURCE = {'source_id': 'seoul-rent', 'page': 1, 'quote': '수혜자는 중복 지원을 받을 수 없다', 'finding': '중복 지원 불가'}

    def unwrapped(self, payload, issues=1):
        if isinstance(payload['input'], list):
            payload = {**payload, 'input': payload['input'][0]['content']}
        return response(result_for(payload, issues))

    def research_source(self, doc_id='research', title='기초연구사업 시행계획 안내'):
        return self.add_source(doc_id, pages=['한국연구재단 기초연구사업 신진연구자 지원'], title=title)

    def recording(self, seen, issues=1):
        def reply(payload, key):
            seen.append(payload)
            return self.unwrapped(payload, issues)
        return reply

    @staticmethod
    def item_fields(payload):
        return payload['text']['format']['schema']['properties']['items']['items']['properties']

    def test_note_rounds_are_capped_then_the_moderator_must_answer(self):
        run = self.selected_run()
        self.run_steps(run, 1)  # The opening statement.
        notes = [self.tool_call('note_issue', {'issue': f'메모 {n}', 'reason': '이유', 'page': 1, 'quote': '임대인은 임대차 신고에 협조한다.', 'search_terms': []}, f'c{n}')
                 for n in range(MAX_TOOL_ROUNDS)]
        with patch('server.integrations.transport.call', side_effect=lambda payload, key: notes.pop(0) if notes else self.unwrapped(payload)) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '2'})
        run.refresh_from_db()
        self.assertEqual(run.error, '')
        self.assertEqual(model.call_args_list[MAX_TOOL_ROUNDS].args[0]['tool_choice'], 'none')

    def test_issues_step_asks_for_search_terms(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        model, _ = self.run_steps(run, 1)
        self.assertIn('search_terms', self.item_fields(model.call_args.args[0]))
        run.refresh_from_db()
        self.assertEqual(run.steps[0]['result']['items'][0]['search_terms'], ['기초연구사업'])

    def test_issue_search_sends_the_issue_with_its_quote_and_records_the_mode(self):
        self.research_source()
        run = self.selected_run()
        issue = run.steps[0]['result']['items'][0]
        with patch('server.agents.runner.related', return_value=[]) as lookup, patch('server.integrations.transport.call', side_effect=report_response):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        self.assertEqual(lookup.call_args.kwargs['issue'], f"{issue['issue']} {issue['citation']['quote']}")
        run.refresh_from_db()
        self.assertEqual(run.steps[1]['search']['mode'], 'lexical')

    def test_first_statement_gets_issue_evidence_and_later_ones_reuse_it(self):
        self.research_source()
        run = self.selected_run()
        seen = []
        with patch('server.integrations.transport.call', side_effect=self.recording(seen)):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        opening = seen[0]
        self.assertNotIn('tools', opening)
        self.assertNotIn('tool_choice', opening)
        data = json.loads(opening['input'])
        self.assertEqual(list(data)[:3], ['pages', 'issue_evidence', 'history'])  # The same opening text on every turn of the issue, for the model's cache.
        self.assertEqual((data['issue_evidence'][0]['id'], data['issue_evidence'][0]['title']), ('E1', '기초연구사업 시행계획 안내'))
        self.assertEqual(self.item_fields(opening)['evidence']['items']['properties']['id']['enum'], ['E1'])
        run.refresh_from_db()
        step = run.steps[1]
        self.assertEqual((step['evidence'][0]['id'], step['search']['found'], step['result']['items'][0]['evidence'][0]['id']), ('E1', 1, 'E1'))
        seen.clear()
        with patch('server.agents.runner.related') as lookup, patch('server.integrations.transport.call', side_effect=self.recording(seen)):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '2'})
        lookup.assert_not_called()
        statement = next(payload for payload in seen if stage_of(payload) == 'debate')
        self.assertEqual(json.loads(statement['input'])['issue_evidence'][0]['id'], 'E1')
        run.refresh_from_db()
        self.assertNotIn('evidence', run.steps[2])

    def test_issue_without_evidence_omits_the_field(self):
        self.add_source('other', pages=['다른 내용'], title='다른 공고 안내문입니다')
        run = self.selected_run()
        with patch('server.integrations.transport.call', side_effect=report_response) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        self.assertNotIn('evidence', self.item_fields(model.call_args.args[0]))
        run.refresh_from_db()
        self.assertEqual((run.error, run.steps[1]['evidence']), ('', []))

    def test_evidence_ids_stay_unique_across_issues_and_retries(self):
        self.research_source()
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_steps(run, 1, reply=two_issues)
        calls = []
        def first_rejected(payload, key):
            out = result_for(payload, 2)
            if not calls:
                out['items'][0]['citation'] = {'page': 1, 'quote': '문서에 없는 인용문입니다'}
            calls.append(payload)
            return response(out)
        with patch('server.integrations.transport.call', side_effect=first_rejected):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        run.refresh_from_db()
        self.assertEqual((run.error, len(calls), [e['id'] for e in run.steps[1]['evidence']]), ('', 2, ['E1']))
        self.run_steps(run, 4, reply=two_issues)  # Two more statements, the moderator closes, the second issue opens.
        run.refresh_from_db()
        self.assertEqual([[e['id'] for e in step['evidence']] for step in run.steps if 'evidence' in step], [['E1'], ['E2']])

    def note_run(self, **note):
        # A run whose first issue is debated and closed, then the added note opens.
        from django.utils import timezone
        run = self.selected_run()
        run.notes.create(step=1, during='s1-i1', issue='임대인의 신고 협조 부담', reason='신고협조의무가 임대인에게 넘어온다',
                         page=1, quote='임대인은 임대차 신고에 협조한다.', added_at=timezone.now(), **note)
        self.run_steps(run, 5)  # Three statements and the close on the first issue, then the note opens.
        run.refresh_from_db()
        self.assertTrue(run.steps[5]['moderator']['next'][0]['issue_id'].startswith('note-'))
        return run.steps[5]

    def test_added_note_issues_search_with_the_terms_the_moderator_wrote(self):
        self.add_source('note-source', pages=['임대차 신고협조의무 안내'], title='신고 안내 공고문입니다')
        self.add_source('noise', pages=['임대인의 부담이 넘어온다는 의견'], title='다른 공고 안내문입니다')
        self.assertEqual([e['source_id'] for e in self.note_run(search_terms=['신고협조의무'])['evidence']], ['note-source'])
        # A note from before the tool asked for terms gets no evidence rather than whatever its sentence's words happen to match.
        self.assertEqual(self.note_run()['evidence'], [])

    def test_final_gets_only_the_cited_evidence(self):
        self.research_source()
        self.research_source('research-2', '기초연구사업 예산 보도자료')
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        seen = []
        self.run_to_end(run, reply=self.recording(seen))
        final = next(payload for payload in seen if stage_of(payload) == 'final')
        data = json.loads(final['input'])
        self.assertEqual((list(data)[:2], [e['id'] for e in data['evidence']]), (['pages', 'evidence'], ['E1']))  # E2 was found but never cited.
        self.assertEqual(self.item_fields(final)['evidence']['items']['properties']['id']['enum'], ['E1'])
        run.refresh_from_db()
        self.assertEqual([e['id'] for e in run.steps[-1]['evidence']], ['E1'])
        # Nothing cited in the debate: the final step has no evidence field.
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        seen = []
        def uncited(payload, key):
            seen.append(payload)
            out = result_for({**payload, 'input': payload['input'][0]['content']} if isinstance(payload['input'], list) else payload)
            for item in out.get('items', []) if stage_of(payload) == 'debate' else []:
                item['evidence'] = []
            return response(out)
        self.run_to_end(run, reply=uncited)
        self.assertNotIn('evidence', self.item_fields(next(payload for payload in seen if stage_of(payload) == 'final')))

    def test_final_evidence_lists_each_document_once(self):
        # Issues on one program find the same documents under new numbers; the final step needs each passage once.
        self.research_source()
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        seen = []
        self.run_to_end(run, reply=self.recording(seen, issues=2))
        data = json.loads(next(payload for payload in seen if stage_of(payload) == 'final')['input'])
        self.assertEqual([e['id'] for e in data['evidence']], ['E1'])  # The second issue cited E2, the same page.

    def test_runs_without_the_evidence_prompt_read_the_document_only(self):
        run = self.selected_run()  # No server sources at all.
        with patch('server.integrations.transport.call', return_value=self.role_result()) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        self.assertNotIn('tools', model.call_args.args[0])
        self.assertNotIn('issue_evidence', json.loads(model.call_args.args[0]['input']))
        self.research_source()
        run = self.selected_run()
        run.prompts.pop('evidence')  # A run started before evidence existed, or evaluate --no-sources.
        run.save()
        with patch('server.integrations.transport.call', return_value=self.role_result()) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        self.assertNotIn('issue_evidence', json.loads(model.call_args.args[0]['input']))
        run.refresh_from_db()
        self.assertNotIn('evidence', run.steps[1])

    def test_call_log_keeps_cached_tokens(self):
        for usage in ({'input_tokens': 10, 'output_tokens': 2, 'input_tokens_details': {'cached_tokens': 1024}},
                      {'prompt_tokens': 10, 'completion_tokens': 2, 'prompt_tokens_details': {'cached_tokens': 1024}}):
            with patch('server.integrations.transport.call', return_value={**response(ANALYSIS), 'usage': usage}):
                self.client.post('/', {'text': TEXT})
            self.assertEqual(ReviewRun.objects.latest('id').calls[0]['cached_tokens'], 1024)

    def test_old_runs_still_list_their_cited_sources(self):
        # Runs from before the evidence numbers stored a copied quote on each item; they show the same list and cards.
        run = self.completed_run()
        source = {**self.GOOD_SOURCE, 'title': '국토부 청년월세 공고', 'version': '2026년 1회차', 'issuer': '국토교통부', 'kind': '정책', 'source_url': 'https://example.go.kr/1'}
        for stage in (-1, 3):
            run.steps[stage]['result']['items'][0]['sources'] = [source]
        run.steps[-1]['research'] = [{'tool': 'search_sources', 'input': '청년월세 중복', 'found': 1}]
        run.save()
        page = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        for shown in ('에이전트가 참고한 서버 자료', '다른 자료에서 확인한 내용', '수혜자는 중복 지원을 받을 수 없다', 'rel="noopener"'):
            self.assertContains(page, shown)
        self.assertNotContains(page, '자료 조회')
        self.assertEqual([cite['label'] for cite in evidence(run)[0]['cites']], ['쟁점 토론 · 지자체', '주의 조항 정리'])

    def test_chat_transport_carries_tool_turns_both_ways(self):
        class Body:
            sent = None
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return json.dumps({'choices': [{'finish_reason': 'tool_calls', 'message': {'content': None, 'tool_calls': [
                {'id': 'c2', 'type': 'function', 'function': {'name': 'read_source', 'arguments': '{}'}}]}}]}).encode()
        def opened(request, timeout):
            Body.sent = json.loads(request.data)
            return Body()
        payload = {'model': 'm', 'instructions': 'i', 'max_output_tokens': 10, 'tool_choice': 'none',
                   'tools': [{'type': 'function', 'name': 'search_sources', 'parameters': {}}],
                   'input': [{'role': 'user', 'content': 'u'}, {'type': 'function_call', 'call_id': 'c1', 'name': 'search_sources', 'arguments': '{}'},
                             {'type': 'function_call_output', 'call_id': 'c1', 'output': 'r'}]}
        with patch('server.integrations.transport.provider', return_value=('https://x', 'chat_completions')), \
                patch('server.integrations.transport.urlopen', side_effect=opened):
            result = transport.call(payload, 'k')
        self.assertEqual([m['role'] for m in Body.sent['messages']], ['system', 'user', 'assistant', 'tool'])
        self.assertEqual(Body.sent['tools'][0]['function']['name'], 'search_sources')
        self.assertEqual(Body.sent['tool_choice'], 'none')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['output'][0], {'type': 'function_call', 'call_id': 'c2', 'name': 'read_source', 'arguments': '{}'})

    def test_parallel_tool_calls_share_one_assistant_turn(self):
        call = lambda n: {'type': 'function_call', 'call_id': n, 'name': 'search_sources', 'arguments': '{}'}
        answer = lambda n: {'type': 'function_call_output', 'call_id': n, 'output': 'r'}
        messages = transport.chat_messages({'instructions': 'i', 'input': [{'role': 'user', 'content': 'u'}, call('a'), call('b'), answer('a'), answer('b'), call('c'), answer('c')]})
        self.assertEqual([m['role'] for m in messages], ['system', 'user', 'assistant', 'tool', 'tool', 'assistant', 'tool'])
        self.assertEqual([c['id'] for c in messages[2]['tool_calls']], ['a', 'b'])

    def test_load_sources_keeps_only_documents_that_passed_their_gates(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            base = Path(folder) / 'data'
            (base / 'reviewed').mkdir(parents=True)
            docs = [{'doc_id': name, 'kind': 'policy', 'title': name, 'issuer': '기관', 'version': '1회차', 'source_url': 'https://x.go.kr', 'published_on': '2026-04-30',
                     'external_send_ok': ok, 'gate': {'technical': 'pass', 'rights': rights}} for name, ok, rights in
                    [('good', True, 'pass'), ('no-send', False, 'pass'), ('no-rights', True, 'hold')]]
            (base / 'reviewed' / 'documents.jsonl').write_text('\n'.join(map(json.dumps, docs)))
            opinions = [{'opinion_id': f'op-{status}', 'doc_id': doc, 'source_type': '회의록', 'author_group': '청년', 'text': '의견 본문', 'submitted_on': '2026-08-10',
                         'source_url': 'https://x.go.kr', 'review_status': status} for doc, status in [('good', 'reviewed'), ('good', 'pending'), ('no-send', 'reviewed')]]
            (base / 'reviewed' / 'opinions.jsonl').write_text('\n'.join(map(json.dumps, opinions)))
            (base / 'processed' / 'good').mkdir(parents=True)
            (base / 'processed' / 'good' / 'pages.json').write_text(json.dumps([{'page': 1, 'text': '본문'}]))
            self.add_source('dropped-gate')
            call_command('load_sources', stdout=StringIO())
        self.assertEqual({s.doc_id: s.kind for s in Source.objects.all()}, {'good': 'policy', 'op-reviewed': 'opinion'})
        self.assertEqual(Source.objects.get(doc_id='good').pages, ['본문'])
        self.assertEqual(str(Source.objects.get(doc_id='good').published_on), '2026-04-30')
        self.assertEqual(str(Source.objects.get(doc_id='op-reviewed').published_on), '2026-08-10')

    def briefing_rows(self, folder, rows):
        reviewed = Path(folder) / 'data' / 'reviewed'
        reviewed.mkdir(parents=True, exist_ok=True)
        with gzip.open(reviewed / 'briefing.jsonl.gz', 'wt', encoding='utf-8') as out:
            out.write('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows))

    def briefing_row(self, number, technical='pass', rights='pass', text=None):
        return {'doc_id': f'briefing-{number}', 'kind': 'policy', 'title': f'기초연구 예산 발표 {number}', 'issuer': '과학기술정보통신부',
                'version': '정책브리핑 2026-11-12', 'published_on': '2026-11-12', 'source_url': f'https://www.korea.kr/{number}', 'kogl_type': '1',
                'text': text or f'기초연구 사업 본문 {number}', 'gate': {'technical': technical, 'rights': rights, 'content': 'auto'}}

    def test_load_sources_reads_the_briefing_file_with_its_automatic_gate(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            self.briefing_rows(folder, [self.briefing_row(1), self.briefing_row(2, rights='hold'), self.briefing_row(3, technical='hold')])
            call_command('load_sources', stdout=StringIO())
        source = Source.objects.get()
        self.assertEqual((source.doc_id, source.pages, source.published_on.isoformat()), ('briefing-1', ['기초연구 사업 본문 1'], '2026-11-12'))
        self.assertEqual(source.search_text, compact('기초연구 예산 발표 1 과학기술정보통신부 기초연구 사업 본문 1'))
        self.assertEqual(len(source.digest), 64)

    def test_load_sources_skips_unchanged_rows_and_drops_removed_ones(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            self.briefing_rows(folder, [self.briefing_row(1), self.briefing_row(2)])
            call_command('load_sources', stdout=StringIO())
            with CaptureQueriesContext(connection) as queries:
                call_command('load_sources', stdout=StringIO())
            self.assertEqual([q['sql'][:30] for q in queries if q['sql'].startswith(('INSERT', 'UPDATE'))], [])
            self.briefing_rows(folder, [self.briefing_row(1, text='바뀐 본문'), self.briefing_row(2, rights='hold')])
            call_command('load_sources', stdout=StringIO())
        self.assertEqual(list(Source.objects.values_list('doc_id', 'pages')), [('briefing-1', ['바뀐 본문'])])

    def test_load_keeps_server_fetched_briefing(self):
        # News the server fetched itself is in no file; a row whose gate failed in the file still goes.
        self.add_source('briefing-999', title='서버가 받은 청년 뉴스')
        self.add_source('briefing-1', title='관문을 잃을 뉴스')
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            self.briefing_rows(folder, [self.briefing_row(1, rights='hold')])
            call_command('load_sources', stdout=StringIO())
        self.assertEqual(list(Source.objects.values_list('doc_id', flat=True)), ['briefing-999'])

    def youth_row(self, number, text=None):
        return self.briefing_row(number, text=(text or f'청년 연구자 지원 사업 {number}번의 대상과 기준을 안내합니다. ') * 3)

    def test_load_builds_chunks_for_new_changed_and_unchunked_sources(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            self.briefing_rows(folder, [self.youth_row(1), self.youth_row(2)])
            call_command('load_sources', stdout=StringIO())
            kept = list(Chunk.objects.filter(source__doc_id='briefing-2').values_list('pk', flat=True))
            self.assertTrue(kept and Chunk.objects.filter(source__doc_id='briefing-1').exists())
            self.briefing_rows(folder, [self.youth_row(1, text='청년 연구자 지원 사업이 바뀌었습니다. '), self.youth_row(2)])
            call_command('load_sources', stdout=StringIO())
            self.assertEqual(list(Chunk.objects.filter(source__doc_id='briefing-2').values_list('pk', flat=True)), kept)
            self.assertIn('바뀌었습니다', Chunk.objects.filter(source__doc_id='briefing-1').first().text)
            Chunk.objects.filter(source__doc_id='briefing-2').delete()
            call_command('load_sources', stdout=StringIO())
        self.assertTrue(Chunk.objects.filter(source__doc_id='briefing-2').exists())

    def test_embed_sources_reuses_saved_vectors(self):
        encoded = []
        def encode(texts):
            encoded.extend(text for text in texts if text != PROBE)
            return numpy.ones((len(texts), 768), dtype=numpy.float32)
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), patch('server.agents.tools.embedding.encode', side_effect=encode):
            self.briefing_rows(folder, [self.youth_row(1), self.youth_row(2)])
            call_command('embed_sources', stdout=StringIO())
            first = len(encoded)
            self.assertTrue(first)
            call_command('embed_sources', stdout=StringIO())
            self.assertEqual(len(encoded), first)
            self.briefing_rows(folder, [self.youth_row(1, text='청년 연구자 지원 사업이 바뀌었습니다. '), self.youth_row(2)])
            call_command('embed_sources', stdout=StringIO())
            self.assertTrue(all('바뀌었습니다' in text for text in encoded[first:]) and len(encoded) > first)
            self.assertEqual(len(saved_vectors(Path(folder) / 'data')), first)
            self.assertTrue((Path(folder) / 'data' / 'reviewed' / 'chunks' / 'probe.npy').exists())

    def news_item(self, number, contents, kogl='1', title=None):
        return ET.fromstring(f'<NewsItem><NewsItemId>{number}</NewsItemId><ApproveDate>11/12/2026 16:45:00</ApproveDate><Title>{title or f"제목 {number}"}</Title>'
                             f'<SubTitle1>부제&lt;br&gt;둘째 줄</SubTitle1><DataContents>&lt;p&gt;{contents}&lt;/p&gt;</DataContents>'
                             f'<MinisterCode>과학기술정보통신부</MinisterCode><OriginalUrl>https://www.korea.kr/{number}</OriginalUrl><KoglType>{kogl}</KoglType></NewsItem>')

    def collected(self, folder):
        with gzip.open(Path(folder) / 'data' / 'reviewed' / 'briefing.jsonl.gz', 'rt', encoding='utf-8') as lines:
            return [json.loads(line) for line in lines]

    def test_collect_briefing_writes_gated_rows(self):
        items = [self.news_item(1, '기초연구 ' * 60), self.news_item(2, '짧은 글'), self.news_item(3, '공공누리 없음 ' * 40, kogl='')]
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), \
                patch('server.management.commands.collect_briefing.news_window', return_value=items) as window:
            call_command('collect_briefing', days=6, stdout=StringIO())
            rows = self.collected(folder)
        self.assertEqual(window.call_count, 2)  # Two three-day windows; the same items in both are kept once.
        self.assertEqual([row['doc_id'] for row in rows], ['briefing-1', 'briefing-2', 'briefing-3'])
        self.assertEqual(rows[0]['text'], briefing_text(items[0]))
        self.assertEqual((rows[0]['published_on'], rows[0]['issuer'], rows[0]['source_url'], rows[0]['kogl_type']),
                         ('2026-11-12', '과학기술정보통신부', 'https://www.korea.kr/1', '1'))
        self.assertEqual([row['gate'] for row in rows], [{'technical': 'pass', 'rights': 'pass', 'content': 'auto'},
                                                          {'technical': 'hold', 'rights': 'pass', 'content': 'auto'},
                                                          {'technical': 'pass', 'rights': 'hold', 'content': 'auto'}])

    def test_collect_briefing_splits_a_full_window_by_day(self):
        def window(start, end):
            # The API returns at most 100 rows; a window that fills them is asked again one day at a time.
            return [self.news_item(n, '본문') for n in range(100)] if start < end else [self.news_item(f'day-{start}', '본문')]
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), \
                patch('server.management.commands.collect_briefing.news_window', side_effect=window):
            call_command('collect_briefing', days=3, stdout=StringIO())
            rows = self.collected(folder)
        self.assertEqual(len([row for row in rows if row['doc_id'].startswith('briefing-day-')]), 3)

    def test_collect_briefing_merges_only_recent_days_into_the_file(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), \
                patch('server.management.commands.collect_briefing.today', return_value=datetime.date(2026, 11, 29)), \
                patch('server.management.commands.collect_briefing.news_window', return_value=[self.news_item(5, '청년 ' * 60)]) as window:
            self.briefing_rows(folder, [{**self.briefing_row(1), 'published_on': '2026-11-20'}])
            call_command('collect_briefing', stdout=StringIO())
            rows = self.collected(folder)
        self.assertEqual(min(call.args[0] for call in window.call_args_list), datetime.date(2026, 11, 18))  # Two days before the newest row.
        self.assertEqual(sorted(row['doc_id'] for row in rows), ['briefing-1', 'briefing-5'])

    def test_refresh_adds_only_new_passing_news(self):
        self.add_source('briefing-2', title='이미 받은 뉴스')
        items = [self.news_item(1, '청년 월세 지원을 확대합니다. ' * 20, title='청년 월세 지원 확대'), self.news_item(2, '이미 있는 뉴스 ' * 40),
                 self.news_item(3, '짧은 글')]
        with patch('server.background.news_window', return_value=items) as window:
            self.assertEqual(background.refresh_briefing(datetime.date(2026, 11, 30)), 1)
        self.assertEqual(window.call_args.args, (datetime.date(2026, 11, 28), datetime.date(2026, 11, 30)))
        news = Source.objects.get(doc_id='briefing-1')
        self.assertEqual((news.title, news.published_on.isoformat(), len(news.digest)), ('청년 월세 지원 확대', '2026-11-12', 64))
        self.assertTrue(news.chunks.exists())
        self.assertFalse(Source.objects.filter(doc_id='briefing-3').exists())

    def test_refresh_survives_fetch_error(self):
        from urllib.error import URLError
        # cycle() closes the thread's own connection; here that would be the test's, so it is left open.
        with patch('server.background.news_window', side_effect=URLError('down')), patch('server.background.close_old_connections'), \
                self.assertLogs('server.background', 'ERROR'):
            background.cycle()

    def test_newest_policy_text_matches_the_briefing_row(self):
        # The same news picked from the latest list must be recognised as the uploaded document, so both build the text alike.
        item = self.news_item(7, '청년 지원 본문', title='청년 정책 발표')
        with patch('server.integrations.policy_suggest.news_window', return_value=[item]):
            policies = newest_youth_policies(k=1, today=datetime.date(2026, 11, 12))
        self.assertEqual(policies[0]['text'], briefing_text(item))

    def test_collect_gov24_keeps_youth_services_and_replaces_only_its_own_rows(self):
        listed = [{'서비스ID': '1', '서비스명': '청년 월세 지원', '지원대상': '무주택 청년', '서비스분야': '주거·자립', '상세조회URL': 'https://plus.gov.kr/1'},
                  {'서비스ID': '2', '서비스명': '노인 돌봄', '지원대상': '65세 이상', '서비스분야': '보호·돌봄', '상세조회URL': 'https://plus.gov.kr/2'}]
        details = [{'서비스ID': '1', '서비스명': '청년 월세 지원', '소관기관명': '서울특별시 강남구', '지원대상': '무주택 청년', '지원내용': '월 20만 원',
                    '선정기준': '중위소득\r\n150% 이하', '법령': None, '수정일시': '2026-08-01'},
                   {'서비스ID': '2', '서비스명': '노인 돌봄', '소관기관명': '보건복지부', '지원대상': '65세 이상', '지원내용': '돌봄', '수정일시': '2026-08-01'}]
        class Body:
            def __init__(self, rows): self.rows = rows
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return json.dumps({'data': self.rows, 'totalCount': 2}).encode()
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)), patch.dict('os.environ', {'GOV24_KEY': 'k'}), \
                patch('server.management.commands.collect_gov24.urlopen', side_effect=[Body(listed), Body(details)]):
            reviewed = Path(folder) / 'data' / 'reviewed'
            reviewed.mkdir(parents=True)
            old = [{'doc_id': 'other', 'gate': {'technical': 'hold', 'rights': 'pass'}, 'external_send_ok': True}, {'doc_id': 'gov24-old'}]
            (reviewed / 'documents.jsonl').write_text('\n'.join(map(json.dumps, old)))
            call_command('collect_gov24', stdout=StringIO())
            rows = [json.loads(line) for line in (reviewed / 'documents.jsonl').read_text().splitlines()]
            call_command('load_sources', stdout=StringIO())
        self.assertEqual([row['doc_id'] for row in rows], ['other', 'gov24-1'])
        source = Source.objects.get()
        self.assertEqual((source.doc_id, source.issuer, str(source.published_on)), ('gov24-1', '서울특별시 강남구', '2026-08-01'))
        self.assertEqual(source.pages, ['서비스명: 청년 월세 지원\n소관기관명: 서울특별시 강남구\n지원대상: 무주택 청년\n선정기준: 중위소득\n150% 이하\n지원내용: 월 20만 원'])

    def issues_result(self):
        return response({'summary': 's', 'items': [{**ITEMS['issues'], 'citation': CITATION}], 'clauses': CLAUSES, 'excluded': []})

    def test_each_call_is_logged_even_when_it_fails(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        ok = dict(self.issues_result(), usage={'total_tokens': 123})
        with patch('server.integrations.transport.call', return_value=ok):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        with patch('server.integrations.transport.call', side_effect=TimeoutError('timeout')):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        run.refresh_from_db()
        self.assertEqual(run.calls[-3]['tokens'], 123)
        self.assertEqual([(call['error'], call['role']) for call in run.calls[-2:]], [('TimeoutError', 0), ('TimeoutError', 0)])

    def test_one_stalled_call_is_retried_without_stopping_the_step(self):
        run = self.create_run()
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        with patch('server.integrations.transport.call', side_effect=[TimeoutError('stall'), self.issues_result()]) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertEqual((model.call_count, run.error, len(run.steps)), (2, '', 1))
        with patch('server.integrations.transport.call', side_effect=ValueError('bad')) as model:
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        self.assertEqual(model.call_count, 1)

    def test_score_counts_gold_issues_near_each_other_per_arm(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            reviewed = Path(folder) / 'data' / 'reviewed'
            (reviewed / 'runs').mkdir(parents=True)
            issue = lambda name, first, second: {'issue_id': name, 'match': [first, second]}
            (reviewed / 'annotations.jsonl').write_text(json.dumps({'doc_id': 'doc', 'stakeholders': [{'group': '임차인', 'match': '임차인'}],
                                                                    'issues': [issue('A', '환수', '국토'), issue('B', '보류', '변경')]}))
            run = {'arm': 'sources', 'analysis': ANALYSIS, 'calls': [{}], 'baseline': '국토부에 선정되면 ' + '가' * 400 + ' 환수될 수 있다',
                   'steps': [{'result': {'items': [{'issue': '국토부 선정 시 환수'}]}}]}
            (reviewed / 'runs' / 'doc-sources.json').write_text(json.dumps(run, ensure_ascii=False), encoding='utf-8')
            out = StringIO()
            call_command('score', stdout=out)
        self.assertIn('doc\tsources\t1/2\tA', out.getvalue())
        self.assertIn('doc\t단일 프롬프트\t0/2', out.getvalue())  # Too far apart to be one claim.
        self.assertIn('이해관계자\t1/1', out.getvalue())

    def test_evaluate_saves_a_time_limited_run_and_leaves_no_row(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(BASE_DIR=Path(folder)):
            base = Path(folder) / 'data'
            (base / 'reviewed').mkdir(parents=True)
            (base / 'processed' / 'doc').mkdir(parents=True)
            (base / 'processed' / 'doc' / 'pages.json').write_text(json.dumps([{'page': 1, 'text': TEXT}]))
            (base / 'reviewed' / 'documents.jsonl').write_text(json.dumps({'doc_id': 'doc', 'title': '월세', 'published_on': '2026-04-30', 'gate': {'technical': 'pass', 'rights': 'pass'}, 'external_send_ok': True}))
            prompts = Path(__file__).resolve().parent.parent / 'prompts'
            (Path(folder) / 'prompts').symlink_to(prompts)
            before = ReviewRun.objects.count()
            def reply(payload, key):
                return response(ANALYSIS) if 'roles' in payload['text']['format']['schema']['properties'] else response(result_for(payload))
            with patch('server.integrations.transport.call', side_effect=reply):
                call_command('evaluate', 'doc', '--no-sources', stdout=StringIO())
            saved = json.loads((base / 'reviewed' / 'runs' / 'doc-document.json').read_text(encoding='utf-8'))
            with patch('server.integrations.transport.call', side_effect=reply):
                call_command('evaluate', 'doc', '--reference-run', str(base / 'reviewed' / 'runs' / 'doc-document.json'), stdout=StringIO())
            paired = json.loads((base / 'reviewed' / 'runs' / 'doc-sources.json').read_text(encoding='utf-8'))
            self.assertEqual(paired['analysis'], saved['analysis'])
            self.assertEqual(paired['baseline'], saved['baseline'])
            self.assertTrue(paired['reused_analysis_and_baseline'])
            self.assertFalse(any(c['stage'] in ('analysis', 'baseline') for c in paired['calls']))

        self.assertEqual(saved['as_of'], '2026-04-30')
        self.assertEqual(json.loads(saved['baseline'])['items'][0]['issue'], '단일 답변')
        self.assertEqual([step['stage'] for step in saved['steps']], ['issues', 'debate', 'debate', 'debate', 'issue_close', 'close', 'final'])
        self.assertEqual(ReviewRun.objects.count(), before)


EN_ROLES = [role('Tenant'), role('Landlord', 'implied'), role('Local government')]
EN_ANALYSIS = dict(ANALYSIS, roles=EN_ROLES)


def strings(value):
    """Every model-written or user-supplied string, so what is left of a page is the interface itself."""
    if isinstance(value, str):
        return [value]
    values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [text for item in values for text in strings(item)]


class LanguageTests(TestCase):
    setUp = ReviewFlowTests.setUp
    create_run = ReviewFlowTests.create_run
    run_steps = ReviewFlowTests.run_steps
    completed_run = ReviewFlowTests.completed_run
    baseline_replies = ReviewFlowTests.baseline_replies
    run_to_end = ReviewFlowTests.run_to_end

    def english_run(self, **extra):
        self.client.get('/?lang=en')
        return self.completed_run(EN_ANALYSIS, **extra)

    def leftover_korean(self, html, run):
        for text in sorted(strings([run.title, run.pages, run.analysis, run.personas, run.steps, run.baseline, run.baseline_items, run.evaluation]), key=len, reverse=True):
            html = html.replace(text, '')
        return re.findall(r'[가-힣]+', html)

    def test_first_screen_switch_changes_the_whole_screen(self):
        home = self.client.get('/')
        self.assertContains(home, 'class="lang-switch" data-lang="ko"')
        self.assertContains(home, '<html lang="ko">')
        self.assertRedirects(self.client.get('/?lang=en'), '/')
        home = self.client.get('/')
        self.assertContains(home, 'class="lang-switch" data-lang="en"')
        self.assertContains(home, '<html lang="en">')
        self.assertEqual(self.leftover_korean(home.content.decode().replace('한국어', ''), ReviewRun()), [])

    def test_unknown_language_is_ignored(self):
        self.client.get('/?lang=fr')
        self.assertContains(self.client.get('/'), 'data-lang="ko"')

    def test_run_keeps_the_language_chosen_at_upload(self):
        run = self.english_run()
        self.assertEqual(run.language, 'en')
        self.client.get('/?lang=ko')
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=summary'), 'Choose a role')
        self.assertEqual(self.create_run().language, 'ko')

    def test_english_run_adds_the_english_instructions_last(self):
        self.client.get('/?lang=en')
        with patch('server.integrations.transport.call', return_value=response(EN_ANALYSIS)) as model:
            self.client.post('/', {'text': TEXT})
        english = (settings.BASE_DIR / 'prompts' / 'lang_en.md').read_text(encoding='utf-8').strip()
        self.assertTrue(model.call_args.args[0]['instructions'].rstrip().endswith(english))
        run = ReviewRun.objects.latest('id')
        self.assertEqual(run.title, 'Policy review')
        self.client.get('/?lang=ko')
        with patch('server.integrations.transport.call', return_value=response(ANALYSIS)) as model:
            self.client.post('/', {'text': TEXT})
        self.assertNotIn(english, model.call_args.args[0]['instructions'])

    def test_every_page_of_an_english_run_is_english(self):
        run = self.english_run()
        pages = [self.client.get(f'/reviews/{run.pk}/?page={page}') for page in ('summary', 'discussion', 'review', 'proposal')]
        pages.append(self.client.get('/'))
        for page in pages:
            self.assertEqual(self.leftover_korean(page.content.decode().replace('한국어', ''), run), [])
        proposal = pages[3].content.decode()
        self.assertIn('Caution: High', proposal)
        self.assertIn('Concentrated discretion', proposal)
        self.assertNotIn('id="evidence"', proposal)  # Nothing cited, so no list at all.

    def test_english_progress_labels(self):
        self.client.get('/?lang=en')
        run = self.create_run(EN_ANALYSIS)
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        state = self.client.get(f'/reviews/{run.pk}/status/', HTTP_ACCEPT='application/json').json()
        self.assertEqual(state['next_label'], 'Sorting the issues')

    def test_english_run_compares_with_the_english_single_prompt(self):
        run = self.english_run(selected='1')
        with patch('server.integrations.transport.call', side_effect=self.baseline_replies('Single answer')) as model:
            page = self.client.post(f'/reviews/{run.pk}/compare/run/', follow=True)
        self.assertIn("I'm a Landlord", model.call_args_list[0].args[0]['instructions'])
        self.assertEqual(page.content.decode().count('How it affects me'), 2)  # Both sides carry the same English field names.
        run.refresh_from_db()
        # The radio's value is the stored Korean answer; only its label is translated.
        self.assertEqual(self.leftover_korean(page.content.decode().replace('value="비슷함"', ''), run), [])
        rated = self.client.post(f'/reviews/{run.pk}/compare/rate/', {'preferred': '비슷함'}, follow=True)
        self.assertContains(rated, 'About the same')
        run.refresh_from_db()
        self.assertEqual(run.evaluation['preferred'], '비슷함')

    def test_english_turn_errors(self):
        self.client.get('/?lang=en')
        run = self.create_run(EN_ANALYSIS)
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        item = lambda stage, **extra: {**ITEMS[stage], 'citation': CITATION, **extra}
        four = {'summary': 's', 'items': [item('issues')] * 4, 'clauses': CLAUSES, 'excluded': ['x']}
        with patch('server.integrations.transport.call', return_value=response(four)):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertIn('Choose at most 3 issues.', run.error)
        self.run_steps(run, 1)
        two = {'summary': 's', 'items': [item('debate', target_ids=['s1-i1'])] * 2}
        with patch('server.integrations.transport.call', return_value=response(two)):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '1'})
        run.refresh_from_db()
        self.assertIn('Write only one item per turn.', run.error)

    def test_english_error_messages(self):
        self.client.get('/?lang=en')
        self.assertContains(self.client.post('/', {'text': ' '}), 'The document needs 1 to 100,000 characters')


def news_item(news_id, title, approved, body='<p>본문&nbsp;내용</p><br><p>둘째 문단</p>', ministry='고용노동부'):
    from xml.etree.ElementTree import fromstring
    return fromstring(f'<NewsItem><NewsItemId>{news_id}</NewsItemId><ApproveDate>{approved}</ApproveDate>'
                      f'<Title><![CDATA[{title}]]></Title><SubTitle1><![CDATA[부제<br>둘째 부제]]></SubTitle1>'
                      f'<DataContents><![CDATA[{body}]]></DataContents><MinisterCode>{ministry}</MinisterCode></NewsItem>')


class LatestPolicyTests(TestCase):
    from datetime import datetime
    run_to_end = ReviewFlowTests.run_to_end
    create_run = ReviewFlowTests.create_run
    completed_run = ReviewFlowTests.completed_run

    def setUp(self):
        ReviewFlowTests.setUp(self)
        cache.clear()

    POLICIES = [{'id': '2', 'title': '청년 월세 지원 확대', 'category': '국토교통부', 'hue': 10, 'text': TEXT,
                 'approved': datetime(2026, 11, 6, 16, 33)},
                {'id': '1', 'title': '청년 첫 취업지원제 신설', 'category': '고용노동부', 'hue': 200, 'text': '다른 본문',
                 'approved': datetime(2026, 11, 5, 9, 0)}]

    def test_walks_back_until_three_youth_titles_newest_first(self):
        from datetime import date
        from .integrations.policy_suggest import newest_youth_policies
        windows = [[news_item('1', '청년 일자리', '11/06/2026 10:00:00'), news_item('2', '단감 수출', '11/06/2026 11:00:00'),
                    news_item('3', '청년 주거', '11/07/2026 09:00:00', ministry='국토교통부')],
                   [], [news_item('4', '청년 연구', '10/30/2026 09:00:00'), news_item('5', '청년 금융', '10/31/2026 09:00:00')],
                   [news_item('6', '청년 마지막', '10/27/2026 09:00:00')]]
        with patch('server.integrations.policy_suggest.news_window', side_effect=windows) as fetch:
            policies = newest_youth_policies(today=date(2026, 11, 9))
        self.assertEqual(fetch.call_count, 3)  # Stops once three are found.
        self.assertEqual(fetch.call_args_list[1].args, (date(2026, 11, 4), date(2026, 11, 6)))
        self.assertEqual([p['id'] for p in policies], ['3', '1', '5'])
        self.assertEqual(policies[1]['category'], '고용노동부')
        self.assertEqual(policies[1]['text'], '청년 일자리\n\n부제\n둘째 부제\n\n본문\xa0내용\n\n둘째 문단')
        self.assertEqual(policies[1]['hue'], policies[2]['hue'])
        self.assertNotEqual(policies[0]['hue'], policies[1]['hue'])

    def save(self, policy, rank, data=None, data_en=None):
        return SavedPolicy.objects.create(id=policy['id'], rank=rank, title=policy['title'], title_en=f'English {policy["id"]}', category=policy['category'],
                                          hue=policy['hue'], approved=policy['approved'].date(), text=policy['text'], data=data or {}, data_en=data_en)

    def test_excluded_ministry_is_skipped_and_the_list_still_fills(self):
        from datetime import date
        from .integrations.policy_suggest import newest_youth_policies
        windows = [[news_item('1', '청년 농업인 지원', '11/08/2026 10:00:00', ministry='농림축산식품부'), news_item('2', '청년 주거', '11/07/2026 09:00:00')],
                   [news_item('3', '청년 일자리', '11/04/2026 09:00:00')]]
        with patch('server.integrations.policy_suggest.news_window', side_effect=windows):
            policies = newest_youth_policies(k=2, today=date(2026, 11, 9))
        self.assertEqual([p['id'] for p in policies], ['2', '3'])  # The ministry's news never counts toward the k found.

    def test_home_loads_the_latest_policies_after_the_page(self):
        with patch('server.background.newest_youth_policies') as fetch:
            page = self.client.get('/')
        fetch.assert_not_called()  # The list is what the server saved at 06:00; a visit never calls the briefing API.
        self.assertContains(page, 'data-latest data-url="/latest/"')
        self.assertContains(page, '<form id="latest-start" method="post" hidden')

    def test_latest_lists_the_saved_policies_newest_first(self):
        self.save(self.POLICIES[1], 1)
        self.save(self.POLICIES[0], 0)
        with patch('server.views.newest_youth_policies', return_value=[]):
            page = self.client.get('/latest/')
        self.assertContains(page, 'data-latest-list')
        self.assertContains(page, '<span class="policy-meta"><span class="policy-category" style="--hue:10">국토교통부</span><small>2026.11.06</small></span>')
        self.assertContains(page, '<strong>청년 월세 지원 확대</strong>', count=2)  # On the card and on its opened text.
        self.assertLess(page.content.index('청년 월세'.encode()), page.content.index('청년 첫 취업'.encode()))
        # Picking a card only opens its full text; starting needs the confirm button.
        self.assertContains(page, 'data-open aria-expanded="false"', count=2)
        self.assertContains(page, '<div class="policy-text">다른 본문</div>')
        self.assertContains(page, '<button class="primary" form="latest-start" name="policy" value="2">')
        self.client.get('/?lang=en')
        with patch('server.views.newest_youth_policies', return_value=[]):
            self.assertContains(self.client.get('/latest/'), '<strong>English 2</strong>', count=2)

    def test_fewer_than_five_saved_are_filled_from_the_briefing_and_run_live(self):
        self.save(self.POLICIES[1], 0)
        newer = {**self.POLICIES[0], 'title': '아직 저장 전인 정책'}
        with patch('server.views.newest_youth_policies', return_value=[newer, self.POLICIES[1]]) as fetch:
            page = self.client.get('/latest/').content.decode()
            self.client.get('/latest/')
        fetch.assert_called_once_with(k=5)  # Cached between visits.
        self.assertLess(page.index('아직 저장 전인 정책'), page.index('청년 첫 취업지원제 신설'))  # Newest first, saved or not.
        self.assertEqual(page.count('class="policy-card"'), 2)  # The saved one is not listed twice.
        self.save({**self.POLICIES[1], 'id': 'farm', 'category': '농림축산식품부'}, 1)  # Saved before the ministry was left out.
        self.assertNotIn('id="latest-farm"', self.client.get('/latest/').content.decode())
        with patch('server.integrations.transport.call', return_value=response(ANALYSIS)):
            result = self.client.post('/', {'policy': '2', 'text': '무시할 본문'})
        run = ReviewRun.objects.latest('pk')
        self.assertRedirects(result, f'/reviews/{run.pk}/', fetch_redirect_response=False)
        self.assertEqual((run.title, run.pages, run.demo), ('아직 저장 전인 정책', [TEXT], ''))

    def test_picked_policy_plays_back_its_saved_run(self):
        saved = self.completed_run()
        template = {'title': '청년 월세 지원 확대', 'pages': saved.pages, 'analysis': saved.analysis, 'personas': saved.personas,
                    'roles': [{'steps': saved.steps, 'notes': [], 'baseline': saved.baseline, 'baseline_items': saved.baseline_items}, None, None]}
        self.save(self.POLICIES[0], 0, template, {**template, 'title': 'Youth rent support'})
        with patch('server.views.REPLAY_DELAY', 0), patch('server.integrations.transport.call') as model:
            result = self.client.post('/', {'policy': '2', 'text': '무시할 본문'})
        model.assert_not_called()
        run = ReviewRun.objects.latest('pk')
        self.assertRedirects(result, f'/reviews/{run.pk}/', fetch_redirect_response=False)
        self.assertEqual((run.title, run.pages, run.demo, run.analysis), ('청년 월세 지원 확대', saved.pages, '2', saved.analysis))
        self.client.get('/?lang=en')
        with patch('server.views.REPLAY_DELAY', 0):
            self.client.post('/', {'policy': '2'})
        self.assertEqual(ReviewRun.objects.latest('pk').title, 'Youth rent support')

    def test_unknown_policy_or_failed_fetch_shows_an_error(self):
        with patch('server.views.newest_youth_policies', return_value=self.POLICIES):
            page = self.client.post('/', {'policy': '99'})
        self.assertContains(page, '선택한 정책을 다시 찾지 못했습니다')
        self.assertFalse(ReviewRun.objects.exists())
        cache.clear()
        # The picker is optional: with nothing saved, a failed or empty fetch leaves nothing on the home page, and a failure is not cached.
        with patch('server.views.newest_youth_policies', side_effect=OSError('down')):
            self.assertEqual(self.client.get('/latest/').content.strip(), b'')
        with patch('server.views.newest_youth_policies', return_value=[]):
            self.assertEqual(self.client.get('/latest/').content.strip(), b'')

    def test_prepare_saves_new_policies_and_drops_the_ones_out_of_the_five(self):
        self.save(self.POLICIES[1], 0)
        self.save({**self.POLICIES[1], 'id': 'old'}, 1)
        built = {'title': '청년 월세 지원 확대', 'pages': [TEXT]}

        def build(title, pages, owner, name, log):
            ReviewRun.objects.create(owner=owner, title=title, pages=pages, prompts={})  # Its working runs are deleted afterwards.
            return built
        with patch('server.background.newest_youth_policies', return_value=self.POLICIES), patch('server.background.build_demo.build', side_effect=build) as make, \
                patch('server.background.transport.dummy_mode', return_value=False), patch('server.background.transport.configuration', return_value=('key', 'model')), \
                patch('server.background.translate_demo.translated', return_value=({**built, 'title': 'Youth rent'}, 2)) as translate:
            background.prepare_policies()
        make.assert_called_once()  # Only the new policy is run; the one already saved is kept, and its missing translation is tried again.
        self.assertEqual(make.call_args.args[:2], ('청년 월세 지원 확대', [TEXT]))
        self.assertEqual(translate.call_count, 2)
        self.assertEqual(list(SavedPolicy.objects.order_by('rank').values_list('id', 'title_en')), [('2', 'Youth rent'), ('1', 'Youth rent')])
        self.assertEqual(SavedPolicy.objects.get(pk='2').data, built)
        self.assertFalse(ReviewRun.objects.exists())
        # A failed build is skipped and tried again next round; an empty list keeps what is saved.
        with patch('server.background.newest_youth_policies', return_value=[{**self.POLICIES[0], 'id': '3'}]), \
                patch('server.background.build_demo.build', side_effect=ValueError('model down')):
            background.prepare_policies()
        self.assertFalse(SavedPolicy.objects.filter(pk='3').exists())
        with patch('server.background.newest_youth_policies', return_value=[]):
            background.prepare_policies()
        self.assertFalse(SavedPolicy.objects.exists())  # The round before had dropped both: only '3' was in the five.

    def test_policies_are_prepared_at_six_in_seoul_and_at_startup_only_when_short(self):
        from zoneinfo import ZoneInfo
        seoul = ZoneInfo('Asia/Seoul')
        self.assertEqual(background.seconds_until_six(datetime.datetime(2026, 12, 15, 5, 30, tzinfo=seoul)), 30 * 60)
        self.assertEqual(background.seconds_until_six(datetime.datetime(2026, 12, 15, 6, 0, tzinfo=seoul)), 24 * 60 * 60)
        with patch('server.background.cycle'), patch('server.background.prepare_policies') as prepare:
            background.daily(startup=True)
            prepare.assert_called_once()
            for rank in range(5):
                self.save({**self.POLICIES[0], 'id': str(rank)}, rank)
            background.daily(startup=True)
            prepare.assert_called_once()
            background.daily()
            self.assertEqual(prepare.call_count, 2)


class DemoTests(TestCase):
    setUp = ReviewFlowTests.setUp
    run_to_end = ReviewFlowTests.run_to_end
    create_run = ReviewFlowTests.create_run
    completed_run = ReviewFlowTests.completed_run

    def test_a_demo_run_plays_back_the_saved_run_without_the_model(self):
        saved = self.completed_run()
        with patch('server.integrations.transport.call', side_effect=[response({'items': [baseline_item('저장된 단일 답변')]})]):
            self.client.post(f'/reviews/{saved.pk}/compare/run/')
        saved.refresh_from_db()
        notes = [{'step': 3, 'during': 'i1', 'issue': '메모 쟁점', 'reason': '이유', 'citation': {'page': 1, 'quote': '임차인은 월세를 지원받는다.'}, 'search_terms': []}]
        template = {'title': '데모', 'pages': saved.pages, 'analysis': saved.analysis, 'personas': saved.personas,
                    'roles': [{'steps': saved.steps, 'notes': notes, 'baseline': saved.baseline, 'baseline_items': saved.baseline_items}, None, None]}
        with patch('server.views.demo_template', return_value=template), patch('server.views.REPLAY_DELAY', 0), \
                patch('server.agents.runner.REPLAY_DELAY', 0), patch('server.agents.runner.CHAT_DELAY', 0), \
                patch('server.integrations.transport.call') as model:
            self.client.post('/demo/', {'sample': 'rent'})
            run = ReviewRun.objects.latest('pk')
            self.assertEqual((run.demo, run.analysis, run.pages), ('rent', saved.analysis, saved.pages))
            self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
            for _ in range(30):
                run.refresh_from_db()
                if run.steps and run.steps[-1]['stage'] == 'final':
                    break
                if [step['stage'] for step in run.steps].count('debate') == 2:
                    # The saved debate cannot change course: no skip bar, and a skip is refused.
                    self.assertNotContains(self.client.get(f'/reviews/{run.pk}/?page=review'), 'class="skip-issue"')
                    skip = self.client.post(f'/reviews/{run.pk}/skip/', {'cursor': str(len(run.steps))}, HTTP_ACCEPT='application/json')
                    self.assertEqual(skip.status_code, 400)
                    self.assertIn('미리 만든 데모 토론', skip.json()['message'])
                self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(len(run.steps))})
            self.client.post(f'/reviews/{run.pk}/compare/run/')
        model.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(run.steps, saved.steps)
        self.assertEqual(list(run.notes.values_list('step', 'issue')), [(3, '메모 쟁점')])
        self.assertEqual(run.baseline_items, [baseline_item('저장된 단일 답변')])
        # A saved answer with more items than the saved review is cut to the same count.
        template['roles'][0]['baseline_items'] = [baseline_item(f'저장 {n}') for n in range(len(saved.steps[-1]['result']['items']) + 3)]
        run.baseline, run.evaluation = '', {}
        run.save()
        with patch('server.views.demo_template', return_value=template), patch('server.integrations.transport.call') as model:
            self.client.post(f'/reviews/{run.pk}/compare/run/')
        model.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(len(run.baseline_items), len(saved.steps[-1]['result']['items']))
        self.assertIn(run.evaluation['pipeline'], ('A', 'B'))

    @patch('server.views.demo_template', return_value=None)  # The live path, as when no saved run ships.
    def test_demo_offers_two_documents_and_greys_out_a_finished_one(self, _):
        page = self.client.get('/demo/')
        self.assertContains(page, 'name="sample" value="stipend">')
        self.assertContains(page, 'name="sample" value="rent">')
        self.assertContains(page, 'data-url="/latest/?demo=1"')
        self.assertNotContains(page, 'id="latest-start"')
        with patch('server.integrations.transport.call', return_value=response(ANALYSIS)):
            result = self.client.post('/demo/', {'sample': 'rent'})
        run = ReviewRun.objects.latest('pk')
        self.assertRedirects(result, f'/reviews/{run.pk}/', fetch_redirect_response=False)
        self.assertEqual((run.title, len(run.pages)), ('2026년 서울시 청년월세지원 모집 공고', 13))
        self.assertIn('청년월세지원', run.pages[0])
        # The fake analysis quotes TEXT, so the rest of the flow runs on that text.
        with patch('server.integrations.transport.call', return_value=response(ANALYSIS)), patch('server.views.read_pages', return_value=[TEXT]):
            self.client.post('/demo/', {'sample': 'rent'})
        run = ReviewRun.objects.latest('pk')
        summary = self.client.get(f'/reviews/{run.pk}/?page=summary')
        self.assertContains(summary, '역할을 고른 기준')
        self.assertContains(summary, '<a href="/demo/" class="brand">')
        self.assertContains(self.client.get('/demo/'), 'name="sample" value="rent">')  # Started but unfinished stays open.
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        self.run_to_end(run)
        discussion = self.client.get(f'/reviews/{run.pk}/?page=discussion')
        self.assertContains(discussion, '쟁점을 고른 기준')
        self.assertContains(discussion, '위험도 기준')
        proposal = self.client.get(f'/reviews/{run.pk}/?page=proposal')
        self.assertContains(proposal, '주의 조항을 고른 기준')
        self.assertContains(proposal, '<a class="primary" href="/demo/">다른 문서로 확인해보기')
        page = self.client.get('/demo/')
        self.assertContains(page, 'name="sample" value="rent" disabled>')
        self.assertContains(page, 'name="sample" value="stipend">')
        self.client.get('/')  # Back on the upload page, the same run links home again.
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=proposal'), '새 문서 살펴보기')

    def test_demo_hides_the_news_start_and_rejects_an_unknown_document(self):
        LatestPolicyTests.save(self, LatestPolicyTests.POLICIES[0], 0)
        with patch('server.views.newest_youth_policies', return_value=[]):
            news = self.client.get('/latest/?demo=1')
        self.assertContains(news, 'data-latest-list')
        self.assertNotContains(news, 'form="latest-start"')
        self.assertContains(self.client.post('/demo/', {'sample': 'other'}), '문서를 다시 골라 주세요.')
        self.assertFalse(ReviewRun.objects.exists())


class DummyModeTests(TestCase):
    def setUp(self):
        for patcher in (patch.dict('os.environ', {'POLICYLENS_DUMMY': '1'}), patch('server.integrations.dummy.DELAY', 0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_every_screen_runs_on_dummy_data_without_a_provider(self):
        from django.core.cache import cache
        cache.clear()
        with patch('server.integrations.transport.urlopen') as network, patch('server.integrations.policy_suggest.urlopen') as briefing:
            background.prepare_policies()  # The 06:00 round, run on the dummy news and model.
            saved = SavedPolicy.objects.order_by('rank').first()
            self.assertEqual((saved.data_en, len(saved.data['roles']), all(saved.data['roles'])), (None, 3, True))
            self.assertIn('[더미]', self.client.get('/latest/').content.decode())
            self.client.post('/', {'text': TEXT + ' 지원 기한은 공고일부터 30일 이내로 한다. 세부 기준은 시행 지침으로 정한다.'})
            run = ReviewRun.objects.latest('pk')
            self.assertEqual((run.provider, run.model, len(run.analysis['roles'])), ('dummy', 'dummy-model', 3))
            self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
            for _ in range(40):
                run.refresh_from_db()
                if run.steps and run.steps[-1]['stage'] == 'final':
                    break
                self.client.post(f'/reviews/{run.pk}/step/', {'cursor': str(len(run.steps))})
            self.client.post(f'/reviews/{run.pk}/compare/run/')
            network.assert_not_called()
            briefing.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(run.error, '')
        self.assertEqual(run.steps[-1]['stage'], 'final')
        self.assertEqual([step['stage'] for step in run.steps].count('issue_close'), 3)
        self.assertEqual(run.notes.count(), 1)
        self.assertTrue(run.baseline_items)
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=discussion'), '관련 낮음')
        self.assertContains(self.client.get(f'/reviews/{run.pk}/?page=review'), '더미 메모')

    def test_a_dummy_run_does_not_continue_on_a_real_provider(self):
        self.client.post('/', {'text': TEXT})
        run = ReviewRun.objects.latest('pk')
        self.client.post(f'/reviews/{run.pk}/select/', {'role': '0'})
        with patch('server.integrations.transport.dummy_mode', return_value=False), patch('server.integrations.transport.configuration', return_value=('key', 'model')):
            self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'})
        run.refresh_from_db()
        self.assertIn('모델 제공자 설정이 변경', run.error)


class SurveyLanguageTests(TestCase):
    def test_an_english_survey_shows_english_and_stores_the_korean_answers(self):
        from .models import SurveyResponse
        self.assertRedirects(self.client.get('/survey/?lang=en'), '/survey/')
        page = self.client.get('/survey/')
        self.assertContains(page, 'class="lang-switch" data-lang="en"')
        self.assertContains(page, 'Thank you for taking part in the PolicyLens user study')
        self.assertNotContains(page, '설문 시작하기')
        self.client.post('/survey/', {'consent': 'yes'})
        page = self.client.get('/survey/')
        self.assertContains(page, 'value="전혀 모른다"')  # The stored value stays Korean...
        self.assertContains(page, '> Nothing at all</label>')  # ...and the label is English.
        self.client.post('/survey/', {'1-1': '전혀 모른다', '1-2': '0회', '1-3': ['기타'], '1-3-other': 'too long', '1-4': '신청한 적이 없다'})
        saved = SurveyResponse.objects.get()
        self.assertEqual(saved.data['language'], 'en')
        self.assertEqual(saved.data['common']['1-3'], ['기타: too long'])
        page = self.client.get('/survey/')
        self.assertContains(page, 'Seoul Youth Monthly Rent Support') if saved.order[0] == 'rent' else self.assertContains(page, 'Hope Double Youth Savings Account')
        self.assertContains(page, 'Show summary')
        self.assertContains(page, '<a href="/survey/" class="brand">')  # The logo leads back to the survey, not the demo page.

    def test_the_demo_plays_the_translated_runs_in_english(self):
        from .views import demo_template
        folder = settings.BASE_DIR / 'data' / 'demo'
        for key in ('stipend', 'rent'):
            if not (folder / f'{key}.en.json').exists():
                self.assertEqual(demo_template(key, 'en'), demo_template(key, 'ko'))  # No translation yet: the Korean runs play.
                continue
            ko, en = demo_template(key, 'ko'), demo_template(key, 'en')
            self.assertEqual(en['pages'], ko['pages'])  # Quotes are checked against the same Korean pages.
            self.assertNotEqual(en['analysis']['summary'], ko['analysis']['summary'])


class SurveyFlowTests(TestCase):
    setUp = ReviewFlowTests.setUp
    create_run = ReviewFlowTests.create_run
    run_to_end = ReviewFlowTests.run_to_end
    completed_run = ReviewFlowTests.completed_run

    def test_a_session_from_the_earlier_survey_starts_over(self):
        self.client.get('/survey/')
        session = self.client.session
        session['survey'] = {'participant': 'P-OLD', 'order': ['stipend', 'rent'], 'round': 0, 'stage': 'pre', 'rounds': [{'policy': 'stipend'}, {'policy': 'rent'}]}
        session.save()
        response = self.client.get('/survey/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session['survey']['stage'], 'intro')
        self.assertNotEqual(self.client.session['survey']['participant'], 'P-OLD')

    def test_a_survey_run_starts_from_the_saved_analysis_runs_ahead_and_rates_a_then_b_then_the_choice(self):
        from . import views
        from .models import SurveyResponse
        self.client.post('/survey/', {'consent': 'yes'})
        self.client.post('/survey/', {'1-1': '전혀 모른다', '1-2': '0회', '1-3': ['특별한 어려움이 없었다'], '1-4': '신청한 적이 없다'})
        self.client.post('/survey/', {'1-5': '전혀 몰랐다'})
        key = SurveyResponse.objects.get().order[0]
        saved = {'pages': [TEXT], 'analysis': {**ANALYSIS, 'roles': [{**role, 'questions': ['지금 월세가 얼마예요?', '다른 지원을 받나요?', '언제 일을 시작했나요?']} for role in ANALYSIS['roles']]},
                 'personas': [role['persona'] for role in ANALYSIS['roles']]}
        folder = Path(tempfile.mkdtemp())
        (folder / f'{key}.ko.json').write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')
        with patch('server.survey.SURVEY_FOLDER', folder), patch('server.integrations.transport.call') as model:
            start = self.client.post('/survey/', {'action': 'start'})
        model.assert_not_called()  # The fixed analysis and questions come from the file.
        run = ReviewRun.objects.get()
        self.assertRedirects(start, f'/reviews/{run.pk}/', fetch_redirect_response=False)
        self.assertEqual((run.pages, run.demo), ([TEXT], ''))
        self.assertContains(self.client.get(f'/reviews/{run.pk}/'), '지금 월세가 얼마예요?')
        with patch('server.views.run_ahead') as ahead:
            self.client.post(f'/reviews/{run.pk}/select/', {'role': '0', 'answer-0-0': '50만 원'})
        ahead.assert_called_once_with(run.pk)  # Picking the role starts the rest on the server.
        run.refresh_from_db()
        self.assertEqual(run.personas[0]['user_answers'], [{'question': '지금 월세가 얼마예요?', 'answer': '50만 원'}])
        views.AHEAD.add(run.pk)
        try:
            with patch('server.integrations.transport.call') as model:
                busy = self.client.post(f'/reviews/{run.pk}/step/', {'cursor': '0'}, HTTP_ACCEPT='application/json')
            self.assertEqual(busy.status_code, 409)  # The page only reads the status while the server runs it.
            model.assert_not_called()
        finally:
            views.AHEAD.discard(run.pk)
        with patch('server.views.close_old_connections'):
            with patch('server.integrations.transport.call', side_effect=report_response):
                views.drive(run.pk)  # The thread's body, run here: every step...
            run.refresh_from_db()
            self.assertTrue(run.steps and run.steps[-1]['stage'] == 'final')
            count = len(run.steps[-1]['result']['items'])
            with patch('server.integrations.transport.call', return_value=response({'items': [baseline_item(f'단일 {n}') for n in range(count)]})):
                views.drive(run.pk)  # ...and, once complete, the comparison answer.
        run.refresh_from_db()
        self.assertEqual(len(run.baseline_items), count)
        page = self.client.get('/survey/')
        self.assertContains(page, 'compare-grid is-one')
        self.assertContains(page, 'name="2-1-A"')
        self.assertNotContains(page, 'name="2-1-B"')
        attention = self.client.session['survey']['rounds'][0]['attention']
        self.assertContains(page, f'아래 보기 중 ‘{attention["answer"]}번’을 선택해 주세요')
        names = re.findall(r'name="(2-[1-5])(?:-A)?"', page.content.decode())
        self.assertEqual(list(dict.fromkeys(names)).index('2-3'), attention['position'])  # Asked at the drawn place among the ratings.
        self.assertNotContains(page, '<legend>2-3.')  # Numbered by place on the page, so the check does not stand out.
        self.assertEqual(self.client.session['survey']['rounds'][0]['attention'], attention)
        self.client.get('/survey/')
        self.assertEqual(self.client.session['survey']['rounds'][0]['attention'], attention)  # Drawn once.
        self.client.post('/survey/', {'2-1-A': '4', '2-2-A': '4', '2-3': '3번', '2-4-A': '4', '2-5-A': '5'})
        page = self.client.get('/survey/')
        self.assertContains(page, 'name="2-1-B"')
        self.assertNotContains(page, 'name="2-3"')
        self.client.post('/survey/', {'2-1-B': '2', '2-2-B': '2', '2-4-B': '3', '2-5-B': '1'})
        self.assertContains(self.client.get('/survey/'), 'name="2-6"')
        self.client.post('/survey/', {'2-6': '결과 A', '2-7': '설명이 읽기 편했다', '2-8': ''})
        data = SurveyResponse.objects.get().data
        post = data['rounds'][0]['post']
        self.assertEqual((post['2-1'], post['2-5'], post['2-3'], post['2-6']), ({'A': 4, 'B': 2}, {'A': 5, 'B': 1}, '3번', '결과 A'))
        self.assertEqual((data['round'], data['stage'], data['rounds'][0]['run']), (1, 'pre', run.pk))
        self.assertEqual(data['rounds'][0]['attention'], attention)

    def test_after_both_policies_the_service_questions_come_before_the_prize_page(self):
        from .models import SurveyResponse
        self.client.post('/survey/', {'consent': 'yes'})
        session = self.client.session
        session['survey'] = {**session['survey'], 'stage': 'ui', 'round': 2}
        session.save()
        page = self.client.get('/survey/')
        self.assertContains(page, 'name="3-1"')
        self.assertContains(page, 'class="is-now">서비스 평가')
        self.assertEqual(self.client.post('/survey/', {'3-1': '그렇다'}).status_code, 400)  # 3-2 and 3-3 are required; 3-4 is not.
        self.client.post('/survey/', {'3-1': '그렇다', '3-2': '매우 그렇다', '3-3': '보통이다', '3-4': '토론이 길었다'})
        data = SurveyResponse.objects.get().data
        self.assertEqual((data['stage'], data['ui']), ('thanks', {'3-1': '그렇다', '3-2': '매우 그렇다', '3-3': '보통이다', '3-4': '토론이 길었다'}))
        with patch.dict(os.environ, {'SURVEY_EXPORT_TOKEN': 'secret'}):
            rows = list(csv.reader(self.client.get('/survey/export/', {'token': 'secret'}).content.decode('utf-8-sig').splitlines()))
        self.assertEqual(rows[0][-4:], ['3-1', '3-2', '3-3', '3-4'])
        self.assertEqual(rows[1][-4:], ['그렇다', '매우 그렇다', '보통이다', '토론이 길었다'])

    def test_the_rating_page_waits_for_a_comparison_answer_still_being_made(self):
        from . import views
        from .models import SurveyResponse
        self.client.post('/survey/', {'consent': 'yes'})
        state = self.client.session['survey']
        key = state['order'][0]
        with patch('server.views.run_ahead'):  # The browser takes this run to the end instead.
            review = self.completed_run()
        session = self.client.session
        session['survey'] = {**state, 'stage': 'post_a'}
        session['demo_runs'] = {key: review.pk}
        session.save()
        with patch('server.survey.run_ahead', side_effect=views.AHEAD.add) as ahead:
            page = self.client.get('/survey/')
        views.AHEAD.discard(review.pk)
        ahead.assert_called_once_with(review.pk)
        self.assertContains(page, '결과를 준비하고 있어요')
        self.assertContains(page, 'http-equiv="refresh"')
        self.assertNotContains(page, 'name="2-1-A"')



class RoleQuestionTests(SimpleTestCase):
    def test_each_role_asks_at_most_three_questions_and_may_ask_none(self):
        from .agents.validation import validate_roles
        for count in (0, 3):
            validate_roles([TEXT], {**ANALYSIS, 'roles': [{**ANALYSIS['roles'][0], 'questions': ['질문'] * count}, *ANALYSIS['roles'][1:]]})
        with self.assertRaisesRegex(ValueError, '3개 이내'):
            validate_roles([TEXT], {**ANALYSIS, 'roles': [{**ANALYSIS['roles'][0], 'questions': ['질문'] * 4}, *ANALYSIS['roles'][1:]]})


class RoleQuestionBoxTests(TestCase):
    setUp = ReviewFlowTests.setUp
    create_run = ReviewFlowTests.create_run

    def test_the_box_is_marked_only_for_roles_with_questions(self):
        roles = [ANALYSIS['roles'][0], {**ANALYSIS['roles'][1], 'questions': []}, ANALYSIS['roles'][2]]
        page = self.client.get(f'/reviews/{self.create_run({**ANALYSIS, "roles": roles}).pk}/')
        self.assertContains(page, 'class="text-input me-input me-has-0 me-has-2"')  # CSS shows it only when role 0 or 2 is picked.
        self.assertNotContains(page, 'me-role-1')
        none = [{**role, 'questions': []} for role in ANALYSIS['roles']]
        self.assertContains(self.client.get(f'/reviews/{self.create_run({**ANALYSIS, "roles": none}).pk}/'), 'class="text-input me-input"')


class SurveyResultsTests(TestCase):
    setUp = ReviewFlowTests.setUp
    create_run = ReviewFlowTests.create_run
    run_to_end = ReviewFlowTests.run_to_end
    completed_run = ReviewFlowTests.completed_run

    def response(self, participant, label, scores, choice, attention='3번', created=None):
        from .models import SurveyResponse
        post = {q: {label: mine, 'B' if label == 'A' else 'A': other} for q, (mine, other) in scores.items()}
        record = {'policy': 'rent', 'run': 7, 'policylens_label': label, 'attention': {'answer': 3, 'position': 0},
                  'post': {**post, '2-3': attention, '2-6': choice, '2-7': '설명이 읽기 편했다', '2-8': '서류가 궁금해요'}}
        record['pre'] = {'1-5': '이름만 들어봤다'}
        common = {'1-1': '거의 모른다', '1-2': '0회', '1-3': ['문서가 길어 읽는 데 부담이 되었다', '기타: 시간이 없었다'], '1-4': '신청한 적이 없다'}
        saved = SurveyResponse.objects.create(participant=participant, order=['rent', 'savings'], stage='thanks',
                                              data={'order': ['rent', 'savings'], 'common': common, 'rounds': [record], 'ui': {'3-1': '그렇다', '3-2': '매우 그렇다', '3-3': '보통이다'}})
        if created:
            SurveyResponse.objects.filter(pk=saved.pk).update(created_at=created)

    def test_the_results_page_pairs_scores_by_method_after_the_cutoff(self):
        from datetime import datetime, timezone as tz
        self.response('P-1', 'A', {'2-1': (5, 3)}, '결과 A')
        self.response('P-2', 'B', {'2-1': (4, 4)}, '결과 A')  # PolicyLens was B, so A is the single prompt.
        self.response('P-3', 'A', {'2-1': (1, 5)}, '결과 B', attention='1번')  # Failed the attention check.
        self.response('P-OLD', 'A', {'2-1': (1, 5)}, '결과 B', created=datetime(2026, 12, 7, 7, 0, tzinfo=tz.utc))  # 16:00 KST, before the cutoff.
        self.assertEqual(self.client.get('/survey/results/').status_code, 404)
        with patch.dict(os.environ, {'SURVEY_EXPORT_TOKEN': 'secret'}):
            self.assertEqual(self.client.get('/survey/results/', {'token': 'wrong'}).status_code, 404)
            page = self.client.get('/survey/results/', {'token': 'secret'})
            ratings = page.context['ratings'][0]['groups'][0]
            self.assertEqual((ratings['n'], ratings['policylens'], ratings['llm'], ratings['diff'], ratings['wins'], ratings['ties']), (2, 4.5, 3.5, 1.0, 1, 1))
            self.assertEqual(dict(page.context['choices'][0]['counts']), {'PolicyLens': 1, '단순 프롬프트': 1})
            self.assertEqual((page.context['total'], page.context['failed']), (3, 1))
            self.assertEqual(page.context['ui'][0]['mean'], 4.0)
            self.assertNotContains(page, 'P-OLD')
            everything = self.client.get('/survey/results/', {'token': 'secret', 'all': '1', 'attention': '0'})
            self.assertEqual((everything.context['total'], everything.context['ratings'][0]['groups'][0]['n']), (4, 4))
            pre = {q['id']: dict(q['counts']) for q in page.context['pre']}
            self.assertEqual((pre['1-1']['거의 모른다'], pre['1-3']['기타'], pre['1-3']['문서가 길어 읽는 데 부담이 되었다']), (3, 3, 3))
            self.assertEqual(pre['1-5']['이름만 들어봤다'], 3)
            csv_link = re.search(r'href="(/survey/export/[^"]+)"', page.content.decode()).group(1).replace('&amp;', '&')
            rows = list(csv.reader(self.client.get(csv_link).content.decode('utf-8-sig').splitlines()))
            self.assertEqual(sorted(row[0] for row in rows[1:]), ['P-1', 'P-2', 'P-3'])  # The CSV link keeps the page's period.
            self.assertEqual(len(list(csv.reader(self.client.get('/survey/export/', {'token': 'secret'}).content.decode('utf-8-sig').splitlines()))), 5)

    def test_a_participants_run_shows_both_results_with_their_method(self):
        run = self.completed_run()
        run.baseline, run.evaluation = '단일 프롬프트가 쓴 답변', {'pipeline': 'B'}
        run.save()
        self.assertEqual(self.client.get(f'/survey/results/run/{run.pk}/').status_code, 404)
        with patch.dict(os.environ, {'SURVEY_EXPORT_TOKEN': 'secret'}):
            page = self.client.get(f'/survey/results/run/{run.pk}/', {'token': 'secret'})
            self.assertEqual([(side['label'], side['source']) for side in page.context['results']], [('A', '단일 프롬프트'), ('B', 'PolicyLens')])
            self.assertContains(page, '단일 프롬프트가 쓴 답변')
            self.assertContains(page, run.steps[-1]['result']['items'][0]['issue'])
            self.assertEqual(self.client.get('/survey/results/run/999999/', {'token': 'secret'}).status_code, 404)
