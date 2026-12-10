"""A stand-in for src.task_worker that speaks the same protocol, for the tests of task_processes."""
from __future__ import annotations

import argparse
import json
import os
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--task-fd', type=int, required=True)
    parser.add_argument('--event-fd', type=int, required=True)
    args, _unknown = parser.parse_known_args()
    events = os.fdopen(args.event_fd, 'w', encoding='utf-8', buffering=1)

    def send(message: dict) -> None:
        events.write(json.dumps(message) + '\n')
        events.flush()

    send({'event': 'ready', 'pid': os.getpid()})
    with os.fdopen(args.task_fd, 'r', encoding='utf-8') as tasks:
        for line in tasks:
            message = json.loads(line)
            task, payload = message['task'], message.get('payload') or {}
            if task == 'echo':
                send({'event': 'followup', 'kind': 'note', 'value': payload.get('value')})
                send({'event': 'done', 'result': {'pid': os.getpid(), 'value': payload.get('value')}})
            elif task == 'fail':
                send({'event': 'followup', 'kind': 'before'})
                send({'event': 'error', 'error': 'boom', 'type': 'ValueError', 'traceback': 'Traceback: boom'})
            elif task == 'crash':
                os._exit(3)
            elif task == 'sleep':
                time.sleep(float(payload.get('seconds', 30)))
                send({'event': 'done', 'result': None})


if __name__ == '__main__':
    main()
