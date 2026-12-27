"""Three authorized sources, local inference protocol and revocation."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fod_answer
import fod_search
from test_followup import seed, approve, WORD, PRIVATE, UNKNOWN


class AnswerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        env = patch.dict(os.environ, {'HOME': str(base), 'SOUNDLOG_BASIC_MEMORY_NOTES': ''})
        env.start()
        self.addCleanup(env.stop)
        self.p, _, self.farm, self.ledger, _, selections = seed(base)
        approve(self.p, selections)

    def test_evidence_mode_keeps_three_sources_and_page(self):
        result, files = fod_answer.answer(self.p, {'query': WORD})
        self.assertEqual(result['mode'], 'evidence')
        self.assertEqual({row['module'] for row in result['sources']}, set(fod_search.MODULES))
        self.assertEqual(next(row['ref']['page'] for row in result['sources'] if row['module']=='farmland'), 7)
        self.assertEqual(result['metrics']['modelCalls'], 0)
        self.assertNotIn(PRIVATE, json.dumps(result))
        self.assertNotIn(UNKNOWN, json.dumps(result))
        self.assertIn(self.ledger, files)

    def test_relevance_keeps_all_sources_before_second_excerpt(self):
        groups = [
            {'module':'soundlog','state':'ready','hits':[{'text':'制动较远的测试'},
                                                       {'text':'制动测试记录'}]},
            {'module':'farmersmemory','state':'ready','hits':[{'text':'日结记录制动测试'}]},
            {'module':'farmland','state':'ready','hits':[{'text':'试验资料制动测试'}]}]
        result, _ = fod_answer.evidence_packet(groups,'制动 测试')
        self.assertEqual({row['module'] for row in result[:3]}, set(fod_search.MODULES))
        self.assertEqual(result[0]['text'], '制动测试记录')
        self.assertEqual(result[3]['text'], '制动较远的测试')

    def test_one_source_offline(self):
        self.farm.rename(self.farm.with_name('offline'))
        result, _ = fod_answer.answer(self.p, {'query': WORD})
        self.assertEqual(len(result['sources']), 2)
        self.assertEqual(result['coverage'][-1]['state'], 'offline')

    def test_model_conflict_and_usage(self):
        class Client:
            def request(client, route, body):
                self.assertEqual(route, '/api/chat')
                payload = json.loads(body['messages'][1]['content'])
                self.assertEqual(payload['question'], '记录有何分歧？')
                self.assertNotIn(PRIVATE, str(payload))
                self.assertNotIn(UNKNOWN, str(payload))
                return {'done': True, 'prompt_eval_count': 84, 'eval_count': 20, 'message': {
                    'content': json.dumps({'sections': [
                        {'kind': 'difference', 'text': '样例材料分别写为讨论和原话。', 'sourceIds': [1, 2]}]})}}

        def generate(model, question, sources, usage):
            return fod_answer.generate(model, question, sources, usage, connect=lambda *a, **k: Client())
        result, _ = fod_answer.answer(self.p, {'query': WORD, 'question': '记录有何分歧？', 'model': 'fixture'},
                                      generator=generate)
        self.assertEqual(result['mode'], 'model')
        self.assertEqual(result['sections'][0]['sourceIds'], [1, 2])
        self.assertEqual(result['metrics']['inputTokens'], 84)
        self.assertEqual(result['metrics']['outputTokens'], 20)
        self.assertEqual(result['metrics']['modelCalls'], 1)

    def test_invalid_citation_and_missing_model_fall_back(self):
        class Client:
            def request(self, route, body):
                return {'done': True, 'message': {'content':
                    '{"sections":[{"kind":"difference","text":"越界引用","sourceIds":[99]}]}'}}
        def invalid(model, question, sources, usage):
            return fod_answer.generate(model, question, sources, usage, connect=lambda *a, **k: Client())
        def missing(*args):
            raise ValueError('没有模型')
        for generator in (invalid, missing):
            result, _ = fod_answer.answer(self.p, {'query': WORD, 'model': 'fixture'}, generator=generator)
            self.assertEqual(result['mode'], 'evidence')
            self.assertEqual(result['modelState'], 'unavailable')
            self.assertNotIn('越界引用', str(result))

    def test_revoked_during_generation(self):
        def revoke(*args):
            fod_search.scope_file().write_text('{"version":1,"approved":[]}')
            return []
        with self.assertRaises(ValueError):
            fod_answer.answer(self.p, {'query': WORD, 'model': 'fixture'}, generator=revoke)
