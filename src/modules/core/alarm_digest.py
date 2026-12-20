"""The daily summary of the server, emailed to the super-admins (Super Admin › Alarms, ticket #244).

``figures`` works out what the day was like from the samples kept every minute (see alarms.check): the requests of the
users and of the open pages, the errors, the response times of each type against its goal and its limits, the hours, the
alarms and the machine, each beside the day before. ``page`` draws them as an email: tables and inline styles only, which
is what the mail programs show.
"""
from __future__ import annotations

import html
from statistics import median
from typing import Any

from src.modules.core import alarms

# The colours of each level, as the panel of the alarms and Last 24 Hours show them: (background, text).
LEVELS = {'goal': ('#d9efcb', '#2f610c'), 'above-goal': ('#fbe183', '#5f4b00'), 'warning': ('#f79433', '#4a2300'),
          'critical': ('#b3121d', '#ffffff'), '': ('#eef1f4', '#5b6b7a')}
LEVEL_NAMES = {'goal': 'Within goal', 'above-goal': 'Above goal', 'warning': 'Warning', 'critical': 'Critical', '': 'No requests'}
ORDER = ('', 'goal', 'above-goal', 'warning', 'critical')
TYPE_COLOURS = {'interactive': '#1f6fd0', 'analytical': '#7c4fc4', 'heavy': '#b45f06'}


def _worst(levels) -> str:
    return max(levels, key=ORDER.index, default='')


def _requests(samples: list[dict[str, Any]], part: str = 'requests') -> tuple[int, int]:
    """The requests and the errors of some samples (each request is in WINDOW_MINUTES samples in a row)."""
    counts = [sample.get(part) or {} for sample in samples]
    return (round(sum(int(item.get('count') or 0) for item in counts) / alarms.WINDOW_MINUTES),
            round(sum(int(item.get('errors') or 0) for item in counts) / alarms.WINDOW_MINUTES))


def _type(samples: list[dict[str, Any]], config: dict[str, Any], group: str) -> dict[str, Any]:
    """How a type of request did: its requests, and for each percentile its usual time, its worst one and the share of the
    minutes within its goal, among the minutes with the requests its alarm needs."""
    found: dict[str, Any] = {'key': group, 'label': alarms.GROUPS[group],
                             'requests': round(sum(int(((sample.get('groups') or {}).get(group) or {}).get('count') or 0)
                                                   for sample in samples) / alarms.WINDOW_MINUTES)}
    for metric in alarms.METRICS:
        name = f'{group}_{metric}_'
        values = [stats[metric + '_ms'] for sample in samples
                  if (stats := (sample.get('groups') or {}).get(group)) and int(stats.get('count') or 0) >= config[name + 'min']
                  and stats.get(metric + '_ms') is not None]
        within = sum(1 for value in values if value < config[name + 'goal'] * 1000)
        found[metric] = {'minutes': len(values), 'usual_ms': median(values) if values else None, 'peak_ms': max(values, default=None),
                         'within_percent': round(100 * within / len(values)) if values else None, 'goal_s': config[name + 'goal'],
                         'usual_level': alarms.time_level(median(values), config, group, metric) if values else '',
                         'peak_level': alarms.time_level(max(values), config, group, metric) if values else ''}
    return found


def figures(samples: list[dict[str, Any]], before: list[dict[str, Any]], config: dict[str, Any],
            states: list[dict[str, Any]], since: str, security: list[dict[str, Any]] = ()) -> dict[str, Any]:
    """What the day was like. ``samples`` are those of the last 24 hours and ``before`` those of the 24 hours before them;
    ``states`` the alarms as alarms.overview gives them, ``since`` the first minute of the day (ISO, UTC) and ``security`` the
    addresses banned and usernames locked (access_guard.events)."""
    requests, errors = _requests(samples)
    automatic = _requests([sample for sample in samples if sample.get('automatic')], 'automatic')[0]
    types = [_type(samples, config, group) for group in alarms.GROUPS]
    hours: dict[str, dict[str, Any]] = {}
    for sample in samples:
        hour = hours.setdefault(sample['minute'][:13], {'hour': sample['minute'][11:13], 'samples': [], 'p95': None, 'p99': None, 'users': 0})
        hour['samples'].append(sample)
        stats = sample.get('requests') or {}
        for metric in alarms.METRICS:
            if stats.get(metric + '_ms') is not None:
                hour[metric] = max(hour[metric] or 0, stats[metric + '_ms'])
        hour['users'] = max(hour['users'], int(sample.get('users') or 0))
    by_hour = []
    for _, hour in sorted(hours.items()):
        by_hour.append({'hour': hour['hour'], 'requests': _requests(hour['samples'])[0], 'p95': hour['p95'], 'p99': hour['p99'],
                        'users': hour['users'],
                        **{metric + '_level': '' if hour[metric] is None else alarms.time_level(hour[metric], config, metric=metric)
                           for metric in alarms.METRICS}})
        by_hour[-1]['level'] = _worst([by_hour[-1][metric + '_level'] for metric in alarms.METRICS])
    # (The day starts in the middle of an hour: the 24 latest ones.)
    by_hour = by_hour[-24:]
    number = lambda key: [float(sample[key]) for sample in samples if sample.get(key) is not None]  # noqa: E731
    waits = [float((sample.get('jobs') or {}).get('interactive_seconds') or 0) for sample in samples]
    raised = [{'label': state['label'], 'severity': state['severity'], 'raised_at': state['raised_at'][11:16],
               'cleared_at': '' if state['raised'] else (state.get('cleared_at') or '')[11:16], 'raised': bool(state['raised'])}
              for state in states if state.get('raised') or (state.get('raised_at') or '') >= since]
    levels = [item[metric]['usual_level'] for item in types for metric in alarms.METRICS]
    verdict = ('critical' if any(item['severity'] == 'critical' for item in raised) else 'warning' if raised
               else 'above-goal' if 'above-goal' in levels or _worst(levels) in ('warning', 'critical') else 'goal' if requests else '')
    judged = [hour for hour in by_hour if hour['level']]
    return {
        'requests': requests, 'errors': errors, 'errors_percent': round(100 * errors / requests, 2) if requests else 0.0,
        'automatic': automatic, 'users': max((int(sample.get('users') or 0) for sample in samples), default=0),
        'before': {'requests': _requests(before)[0], 'errors': _requests(before)[1],
                   'users': max((int(sample.get('users') or 0) for sample in before), default=0)} if before else None,
        'types': types, 'hours': by_hour, 'busiest': max(by_hour, key=lambda hour: hour['requests'], default=None),
        'slowest': sorted((hour for hour in judged if hour['level'] != 'goal'), key=lambda hour: -(hour['p95'] or 0))[:3],
        'hours_within_goal': sum(1 for hour in judged if hour['level'] == 'goal'), 'hours_judged': len(judged),
        'alarms': raised, 'verdict': verdict,
        'security': [{'at': event['at'][11:16], 'text': event['text'], 'severity': alarms.RULES_BY_KEY[event['alarm']].severity,
                      'alarm': event['alarm']} for event in security if event['alarm'] in alarms.RULES_BY_KEY],
        'machine': {'cpu_max': max(number('cpu'), default=None), 'cpu_usual': median(number('cpu')) if number('cpu') else None,
                    'memory_max': max(number('memory'), default=None), 'disk': (number('disk') or [None])[-1],
                    'wait_max': max(waits, default=0.0)},
    }


# -- the email ----------------------------------------------------------------------------------------------------------

def _time(milliseconds: float | None) -> str:
    if milliseconds is None:
        return '–'
    seconds = milliseconds / 1000
    return f'{seconds / 60:.1f} min' if seconds >= 120 else f'{seconds:.0f} s' if seconds >= 10 else f'{seconds:.1f} s' if seconds >= 1 \
        else f'{milliseconds:.0f} ms'


def _chip(text: str, level: str, *, bold: bool = True) -> str:
    background, colour = LEVELS[level]
    return (f'<span style="display:inline-block;padding:3px 9px;border-radius:6px;background:{background};color:{colour};'
            f'font-weight:{"bold" if bold else "normal"};white-space:nowrap">{html.escape(text)}</span>')


def _change(now: float, before: float | None) -> str:
    """How a figure stands against that of the day before."""
    if not before:
        return ''
    change = round(100 * (now - before) / before)
    if not change:
        return '<span style="color:#6b7780">same as the day before</span>'
    return f'<span style="color:#6b7780">{"▲" if change > 0 else "▼"} {abs(change)}% on the day before</span>'


def _tile(label: str, value: str, note: str, colour: str) -> str:
    return (f'<td width="50%" valign="top" style="padding:5px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="border-collapse:separate;border:1px solid #dde3e9;border-top:4px solid {colour};border-radius:10px;background:#ffffff">'
            f'<tr><td style="padding:10px 12px"><div style="color:#5b6b7a;font-size:11px;font-weight:bold;letter-spacing:.05em;'
            f'text-transform:uppercase">{html.escape(label)}</div><div style="font-size:26px;line-height:1.2;font-weight:bold;'
            f'color:#12203a">{value}</div><div style="font-size:12px;line-height:1.35;min-height:16px">{note or "&nbsp;"}</div>'
            '</td></tr></table></td>')


def _section(title: str, note: str = '') -> str:
    return (f'<tr><td style="padding:20px 16px 6px"><div style="font-size:16px;font-weight:bold;color:#12203a">{html.escape(title)}</div>'
            + (f'<div style="color:#5b6b7a;font-size:12px;line-height:1.4">{html.escape(note)}</div>' if note else '') + '</td></tr>')


def page(app_name: str, day: str, found: dict[str, Any], link: str = '') -> str:
    """The summary as an email."""
    number = lambda value: f'{int(value):,}'  # noqa: E731
    before = found['before'] or {}
    background, colour = LEVELS[found['verdict']]
    said = {'goal': 'A good day: every response time within its goal', 'above-goal': 'Some response times above their goal',
            'warning': 'Warnings raised during the day', 'critical': 'Critical alarms raised during the day',
            '': 'No requests of users in the period'}[found['verdict']]
    rows = [
        # The band of the title and the verdict of the day.
        '<tr><td style="padding:18px 16px;background:#0f3d5c;border-radius:14px 14px 0 0;color:#ffffff">'
        f'<div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#a9d3f2">{html.escape(app_name)}</div>'
        f'<div style="font-size:22px;font-weight:bold;line-height:1.25">Server performance</div>'
        f'<div style="font-size:13px;color:#d6e6f2">{html.escape(day)} · the last 24 hours</div></td></tr>',
        f'<tr><td style="padding:11px 16px;background:{background};color:{colour};font-size:15px;font-weight:bold">{html.escape(said)}'
        + (f'<div style="font-size:12px;font-weight:normal">{found["hours_within_goal"]} of the {found["hours_judged"]} hours with requests '
           'within goal</div>' if found['hours_judged'] else '') + '</td></tr>',
        # The day in four figures.
        '<tr><td style="padding:11px 11px 0"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        + _tile('User requests', number(found['requests']), _change(found['requests'], before.get('requests')), '#1f6fd0')
        + _tile('Errors', number(found['errors']),
                f'<span style="color:{"#b3121d" if found["errors_percent"] > 2 else "#6b7780"}">{found["errors_percent"]:g}% of the requests</span>',
                '#b3121d' if found['errors'] else '#3b8a1f')
        + '</tr><tr>'
        + _tile('Users at once', number(found['users']),
                f'<span style="color:#6b7780">{before["users"]} the day before</span>' if before else '', '#7c4fc4')
        + _tile('Automatic requests', number(found['automatic']), '<span style="color:#6b7780">of the open pages, not counted</span>', '#8795a1')
        + '</tr></table></td></tr>',
        _section('Response times', 'The usual time of the day and its worst five minutes, of the minutes with enough requests.'),
    ]
    for item in found['types']:
        cells = ''
        for metric in alarms.METRICS:
            stats = item[metric]
            share = '–' if stats['within_percent'] is None else f"{stats['within_percent']}%"
            cells += (f'<tr><td style="padding:5px 0;font-weight:bold;color:#435360;width:34px">{metric}</td>'
                      f'<td style="padding:5px 4px">{_chip(_time(stats["usual_ms"]), stats["usual_level"])}</td>'
                      f'<td style="padding:5px 4px">{_chip(_time(stats["peak_ms"]), stats["peak_level"], bold=False)}</td>'
                      f'<td align="right" style="padding:5px 0;color:#435360;white-space:nowrap"><b>{share}</b> '
                      f'<span style="color:#6b7780;font-size:11px">under {stats["goal_s"]:g} s</span></td></tr>')
        rows.append(
            f'<tr><td style="padding:5px 16px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="border-collapse:separate;border:1px solid #dde3e9;border-left:5px solid {TYPE_COLOURS[item["key"]]};border-radius:10px">'
            f'<tr><td style="padding:9px 12px"><div style="font-size:14px;font-weight:bold;color:#12203a">{html.escape(item["label"])} '
            f'<span style="font-weight:normal;color:#6b7780;font-size:12px">· {number(item["requests"])} requests</span></div>'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="font-size:13px">'
            '<tr style="color:#6b7780;font-size:11px"><td></td><td style="padding:3px 4px 0">Usual</td><td style="padding:3px 4px 0">Worst</td>'
            f'<td align="right" style="padding:3px 0 0">Within goal</td></tr>{cells}</table></td></tr></table></td></tr>')
    # Hour by hour: a strip of the levels, then the busiest hour and the slowest ones.
    if found['hours']:
        most = max(hour['requests'] for hour in found['hours']) or 1
        width = f'{100 / len(found["hours"]):.2f}%'
        bars = ''.join(
            f'<td width="{width}" height="46" valign="bottom" style="padding:0 1px"><table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0"><tr><td height="{max(2, round(46 * hour["requests"] / most))}" bgcolor="#a9d3f2" '
            f'style="font-size:1px;line-height:1px;border-radius:2px 2px 0 0">&nbsp;</td></tr></table></td>' for hour in found['hours'])
        strip = ''.join(
            f'<td width="{width}" style="padding:0 1px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
            f'<td height="16" bgcolor="{LEVELS[hour["level"]][0]}" style="font-size:1px;line-height:1px;border-radius:3px">&nbsp;</td>'
            '</tr></table></td>' for hour in found['hours'])
        marks = ''.join(f'<td width="{width}" align="center" style="font-size:9px;color:#6b7780;padding-top:2px">'
                        f'{hour["hour"] if index % 3 == 0 else "&nbsp;"}</td>' for index, hour in enumerate(found['hours']))
        legend = ' '.join(f'<span style="display:inline-block;width:9px;height:9px;border-radius:2px;background:{LEVELS[level][0]}"></span> '
                          f'<span style="color:#5b6b7a;font-size:11px">{LEVEL_NAMES[level]}</span>&nbsp;' for level in ('goal', 'above-goal', 'warning', 'critical'))
        rows += [_section('Hour by hour', 'User requests of each hour (UTC), and the level of its worst response time.'),
                 '<tr><td style="padding:4px 16px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                 f'style="table-layout:fixed"><tr style="height:46px">{bars}</tr><tr>{strip}</tr><tr>{marks}</tr></table>'
                 f'<div style="padding-top:6px">{legend}</div></td></tr>']
        notes = []
        if found['busiest'] and found['busiest']['requests']:
            notes.append(f'<b>Busiest hour:</b> {found["busiest"]["hour"]}:00, {number(found["busiest"]["requests"])} requests '
                         f'and {found["busiest"]["users"]} users.')
        for hour in found['slowest']:
            notes.append(f'<b>{hour["hour"]}:00</b> {_chip("p95 " + _time(hour["p95"]), hour["p95_level"])} '
                         f'{_chip("p99 " + _time(hour["p99"]), hour["p99_level"], bold=False)} '
                         f'<span style="color:#6b7780">{number(hour["requests"])} requests</span>')
        rows.append('<tr><td style="padding:6px 16px;font-size:13px;line-height:2">' + '<br>'.join(notes) + '</td></tr>')
    # The alarms of the day.
    rows.append(_section('Alarms'))
    if found['alarms']:
        lines = ''.join(
            f'<tr><td style="padding:4px 0">{_chip(item["severity"].capitalize(), item["severity"])}</td>'
            f'<td style="padding:4px 8px;font-size:13px">{html.escape(item["label"])}</td>'
            f'<td align="right" style="padding:4px 0;font-size:12px;color:#6b7780;white-space:nowrap">'
            + (f'since {item["raised_at"]}, still raised' if item['raised'] else f'{item["raised_at"]} – {item["cleared_at"] or "…"}')
            + '</td></tr>' for item in found['alarms'])
        rows.append(f'<tr><td style="padding:2px 16px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0">{lines}</table></td></tr>')
    else:
        rows.append(f'<tr><td style="padding:2px 16px;font-size:13px">{_chip("None raised", "goal")}</td></tr>')
    # The addresses banned and the usernames locked.
    if found.get('security'):
        count = {key: sum(1 for item in found['security'] if item['alarm'] == key) for key in ('attacks', 'sign_in_locked')}
        rows.append(_section('Security', f"{count['attacks']} addresses attacking the server and {count['sign_in_locked']} usernames locked (UTC)."))
        lines = ''.join(f'<tr><td valign="top" style="padding:4px 8px 4px 0;white-space:nowrap">{_chip(item["at"], item["severity"])}</td>'
                        f'<td style="padding:4px 0;font-size:13px;overflow-wrap:anywhere">{html.escape(item["text"])}.</td></tr>'
                        for item in found['security'][:20])
        more = len(found['security']) - 20
        rows.append(f'<tr><td style="padding:2px 16px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0">{lines}</table>'
                    + (f'<div style="padding:4px 0;color:#6b7780;font-size:12px">… and {more} more.</div>' if more > 0 else '') + '</td></tr>')
    # The machine.
    machine = found['machine']
    percent = lambda value: '–' if value is None else f'{value:.0f}%'  # noqa: E731
    cell = lambda label, value, note='': (  # noqa: E731
        f'<td width="25%" valign="top" style="padding:6px 4px"><div style="color:#5b6b7a;font-size:11px">{label}</div>'
        f'<div style="font-size:17px;font-weight:bold;color:#12203a">{value}</div>'
        f'<div style="color:#6b7780;font-size:11px">{note}</div></td>')
    rows += [_section('Server'),
             '<tr><td style="padding:0 12px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
             + cell('CPU max', percent(machine['cpu_max']), f"usual {percent(machine['cpu_usual'])}")
             + cell('Memory max', percent(machine['memory_max'])) + cell('Disk', percent(machine['disk']))
             + cell('Job wait max', _time(machine['wait_max'] * 1000) if machine['wait_max'] else '0 s') + '</tr></table></td></tr>']
    if link:
        rows.append(f'<tr><td style="padding:16px"><a href="{html.escape(link, quote=True)}" style="display:inline-block;padding:10px 18px;'
                    'border-radius:8px;background:#0b7a75;color:#ffffff;font-weight:bold;text-decoration:none">Open Super Admin › Alarms</a></td></tr>')
    rows.append(f'<tr><td style="padding:14px 16px 18px;color:#6b7280;font-size:12px;border-top:1px solid #e6ebef">Sent automatically by '
                f'{html.escape(app_name)}. Turn it off in Super Admin › Alarms › Alarm settings › Daily summary.</td></tr>')
    return ('<html><body style="margin:0;padding:0;background:#f1f4f6;font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2933;'
            'line-height:1.45"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f4f6"><tr>'
            '<td align="center" style="padding:14px 8px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            'style="max-width:640px;border-collapse:separate;background:#ffffff;border-radius:14px">'
            + ''.join(rows) + '</table></td></tr></table></body></html>')

