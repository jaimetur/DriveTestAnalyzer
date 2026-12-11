"""The demo of the AI Assistant shows an earlier conversation of Demo User: the demo instance has no AI engine (and must
not reach one), so the answers are written by a scripted demo engine, named as such in every answer, that asks the real
tools of the assistant (the scoring, the Non-Qualified Calls, the calculator) and answers only with the figures they
give. Everything else is the assistant itself: the names sent as codes, the tables and charts, the figures checked,
How it was calculated and What was sent."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ENGINE_LABEL = 'Demo engine (scripted)'
QUESTIONS = (
    'What is the scoring of each operator in the latest campaign?',
    'And how many Non-Qualified Calls does each operator have in that campaign, by DT Analyzer RCA root category?',
)
GLOSSARY = (
    ('Focus operator', 'Operator C: the operator the team analyses first in every report of this workspace.'),
    ('Connecting Roads', 'The motorways and A-roads driven between two cities of a campaign.'),
)


def _json_after(text: str, marker: str) -> Any:
    start = text.index(marker) + len(marker)
    return json.JSONDecoder().raw_decode(text[start:].lstrip())[0]


def _figure(value: Any) -> str:
    return f'{float(value):,.2f}'.rstrip('0').rstrip('.')


class ScriptedEngine:
    """Plays the part of the AI engine with fixed steps; the figures come from the tool results it is given (in codes)."""
    id = label = ENGINE_LABEL

    def __init__(self, question_index: int) -> None:
        self.question = question_index

    @staticmethod
    def _step(status: str, note: str = '', calls: list[dict[str, Any]] | None = None, answer: str = '',
              tables: list[dict[str, Any]] | None = None, charts: list[dict[str, Any]] | None = None,
              follow_ups: list[str] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        document = {'status': status, 'note': note,
                    'tool_calls': [{'tool': call['tool'], 'arguments_json': json.dumps(call['arguments'])} for call in calls or []],
                    'answer': answer, 'tables': tables or [], 'charts': charts or [], 'follow_ups': follow_ups or []}
        return document, {'model': 'scripted', 'input_tokens': 0, 'output_tokens': 0}

    @staticmethod
    def _chart(title: str, source: str, view: str = '', chart_type: str = '', x: list[str] | None = None,
               y: list[str] | None = None, series: str = '') -> dict[str, Any]:
        return {'title': title, 'source': source, 'view': view, 'type': chart_type, 'x': x or [], 'y': y or [],
                'series': series, 'styles': [], 'legend': '', 'x_title': '', 'y_title': ''}

    def step(self, _system: str, transcript: list[dict[str, str]]) -> tuple[dict[str, Any], dict[str, Any]]:
        opening = transcript[0]['content']
        context = _json_after(opening, 'Workspace context (JSON):')
        latest = next(item['campaign'] for item in context['campaigns_by_nr_mode'].get('NSA', [])
                      if item.get('newest_rank') == 1)
        results = [_json_after(turn['content'], 'Results of the tools (JSON):') for turn in transcript[1:]
                   if turn['role'] == 'user' and turn['content'].startswith('Results of the tools')]
        if self.question == 0:
            return self._scoring(latest, results)
        return self._nq_calls(latest, results)

    def _scoring(self, latest: str, results: list[Any]):
        if not results:
            return self._step('tools', 'Calculating the scoring of the latest campaign by operator.', [
                {'tool': 'scoring', 'arguments': {'campaigns': ['latest'], 'nr_mode': 'NSA', 'split_by': ['Operator']}}])
        groups = results[0][0]['result']['groups']
        first, second, last = groups[0], groups[1], groups[-1]
        if len(results) == 1:
            return self._step('tools', 'Calculating the gaps to the leader.', [
                {'tool': 'calculate', 'arguments': {'expressions': [f"{first['points']} - {second['points']}",
                                                                    f"{first['points']} - {last['points']}"]}}])
        gaps = [item.get('result') for item in results[1][0]['result'].get('results', [])]
        table = {'title': f'Scoring of {latest} (NSA)', 'columns': ['Operator', 'Points', 'Of', 'Samples'], 'result': '',
                 'rows': [[group['operator'], _figure(group['points']), _figure(group['max_points']), str(group['samples'])]
                          for group in groups]}
        answer = (f"In **{latest}** (NSA), **{first['operator']}** leads with **{_figure(first['points'])}** points out of "
                  f"{_figure(first['max_points'])}, {_figure(gaps[0])} points ahead of {second['operator']}.\n\n"
                  f"- {last['operator']} closes the ranking with {_figure(last['points'])} points, "
                  f"{_figure(gaps[1])} behind the leader.\n"
                  '- Each campaign is scored with the methodology that applies to it, exactly as a Saved Scoring of '
                  'the same selection.')
        return self._step('answer', answer=answer, tables=[table],
                          charts=[self._chart(f'Points of each operator in {latest}', 'S1', 'points')],
                          follow_ups=['Where does the last operator lose most points against the leader?',
                                      f'Break down the scoring of {latest} by Vendor.'])

    def _nq_calls(self, latest: str, results: list[Any]):
        if not results:
            return self._step('tools', 'Counting the Non-Qualified Calls of the campaign.', [
                {'tool': 'nq_calls', 'arguments': {'group_by': ['operator', 'dta_rca_category'],
                                                   'filters': {'campaign': [latest]}, 'limit': 40}}])
        result = results[0][0]['result']
        rows = result['rows']
        by_operator: dict[str, int] = {}
        for row in rows:
            by_operator[row['operator']] = by_operator.get(row['operator'], 0) + int(row['calls'])
        top = rows[0]
        table = {'title': f'Non-Qualified Calls of {latest} by DT Analyzer RCA root category', 'result': '',
                 'columns': ['Operator', 'Root Category', 'Calls', 'Share %'],
                 'rows': [[row['operator'], row['dta_rca_category'] or 'Not identified', str(row['calls']),
                           str(row['share_percent'])] for row in rows]}
        answer = (f"**{latest}** has **{result['total_calls']}** Non-Qualified Calls. The largest group is "
                  f"**{top['operator']}** with **{top['calls']}** calls in *{top['dta_rca_category'] or 'Not identified'}* "
                  f"({top['share_percent']} % of the calls).\n\n"
                  '- The root categories are those of the DT Analyzer RCA, before the decisions of the analysts.\n'
                  '- Open Non-Qualified Calls to see each call with its evidence.')
        return self._step('answer', answer=answer, tables=[table],
                          charts=[self._chart('Non-Qualified Calls by operator and root category', 'T1', chart_type='bar',
                                              x=['Operator'], y=['Calls'], series='Root Category')],
                          follow_ups=['List the JOIN_IDs of the Coverage calls of the leader.',
                                      'How did these categories change against the previous campaign?'])


def seed(core, root: Path) -> None:
    from src.modules.assistant import assistant

    repository = core.repository
    username = 'DEMO'
    conversation_id = assistant.create_conversation(repository, username, 'Scoring and NQ Calls of the latest campaign')
    for index, question in enumerate(QUESTIONS):
        engine = ScriptedEngine(index)
        question_id = assistant.add_message(repository, conversation_id, 'user', question, engine=engine.id)
        answer = assistant.answer_question(engine=engine, repository=repository, workspace_name=core.active_workspace.name,
                                           username=username, conversation_id=conversation_id, question=question,
                                           question_id=question_id)
        message_id = assistant.add_message(repository, conversation_id, 'assistant', answer['content'],
                                           **{key: value for key, value in answer.items() if key != 'content'})
        if index == 0:
            assistant.set_feedback(repository, message_id, username, 'up', '')
    for term, meaning in GLOSSARY:
        assistant.save_glossary_entry(repository, username, term, meaning)
