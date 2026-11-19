"""Parallel work under the owner's chosen bot hierarchy."""
import json
import time
from . import bots
from .store import uid


def function(name, description, properties, required=()):
    return {'type': 'function', 'function': {'name': name, 'description': description,
            'parameters': {'type': 'object', 'properties': properties, 'required': list(required)}}}


TOOLS = [
    function('list_team', 'List your assigned team, specialist instructions, and owner-selected models. Does not change assignments.', {}),
    function('delegate_tasks', 'Start the supplied tasks in parallel on your team and wait for every result. Each bot uses its own owner-selected model and instructions. Inspect and test the actual deliverables yourself before handing off; these reports are claims, not verification.',
             {'tasks': {'type': 'array', 'minItems': 1, 'items': {'type': 'object', 'properties': {
                 'bot_id': {'type': 'string'}, 'task': {'type': 'string'}}, 'required': ['bot_id', 'task']}}}, ['tasks']),
    function('read_team_reports', 'Read reports addressed to you, including work the owner requested directly from a specialist. Inspect actual work before relying on a report.', {})
]


def reports_for(store, bot_id):
    return [r for r in store.all('reports') if r.get('orchestrator_id') == bot_id]


def execute(engine, run, bot, name, args, cancel):
    store = engine.store
    current = store.get('bots', bot['id']) or {}
    if not current.get('is_orchestrator'):
        raise ValueError('This bot has not been designated as an orchestrator by the owner.')
    if name == 'list_team':
        return json.dumps({'team': [bots.summary(b) for b in bots.team(store, bot['id'])]})
    if name == 'read_team_reports':
        return json.dumps({'reports': reports_for(store, bot['id'])})
    if name != 'delegate_tasks':
        raise ValueError('Unknown team tool: ' + name)
    tasks = args.get('tasks')
    if not isinstance(tasks, list) or not tasks:
        raise ValueError('Provide the tasks and bot IDs to delegate.')
    # Validate the whole batch before launching, so malformed work is not half-dispatched.
    chosen = []
    for task in tasks:
        worker = store.get('bots', task.get('bot_id'))
        if not worker or worker['id'] == bot['id']:
            raise ValueError('Choose a specialist other than yourself.')
        if worker.get('report_only_to_orchestrator') and worker.get('orchestrator_id') != bot['id']:
            raise ValueError(worker['name'] + ' reports only to its selected orchestrator.')
        if worker.get('orchestrator_id') != bot['id']:
            raise ValueError(worker['name'] + ' is not assigned to your team. The owner chooses team assignments.')
        if not str(task.get('task', '')).strip():
            raise ValueError('Give each specialist a task.')
        chosen.append((worker, task['task']))
    children, failed, task_ids = [], [], []
    for worker, prompt in chosen:
        if cancel.is_set():
            break
        chat = {'id': uid(), 'title': prompt.strip()[:65], 'bot_id': worker['id'],
                'workspace': run['workspace'], 'provider_id': '', 'model': '', 'archived': False,
                'created': time.time(), 'updated': time.time(), 'parent_run_id': run['id'],
                'orchestrator_id': bot['id']}
        store.put('chats', chat)
        task = store.task_add(prompt, instructions=prompt, bot_id=bot['id'], assignee_id=worker['id'],
                              chat_id=chat['id'], parent_id=run.get('task_id', ''), status='running', data={'run_id': run['id']})
        task_ids.append(task['id'])
        try:
            child = engine.start(chat['id'], prompt, delegation={'parent_run_id': run['id'], 'orchestrator_id': bot['id']})
            children.append(child['id'])
            store.task_update(task['id'], run_id=child['id'], status='running')
            store.event(run['id'], 'delegated', {'run_id': child['id'], 'bot_id': worker['id'], 'name': worker['name'], 'chat_id': chat['id'], 'task_id': task['id']})
        except Exception as error:
            store.task_update(task['id'], status='error', result=str(error))
            failed.append({'bot_id': worker['id'], 'chat_id': chat['id'], 'status': 'error', 'error': str(error)})
    if engine_wait := getattr(engine, 'wait_for_runs', None): engine_wait(children, cancel, timeout=1800)
    else:
        while any(store.get('runs', identity)['status'] in ('queued', 'running', 'waiting') for identity in children):
            if cancel.is_set():
                for identity in children: engine.stop(identity)
            time.sleep(.05)
    result = []
    for index, identity in enumerate(children):
        child = store.get('runs', identity)
        report = store.get('reports', identity)
        if report:
            result.append(report)
        else:
            result.append({'run_id': identity, 'status': child['status'], 'error': child.get('error', 'No report was produced.')})
        if index < len(task_ids):
            artifacts = store.artifacts(run_id=identity, limit=50)
            store.task_update(task_ids[index], status='complete' if child['status'] == 'complete' else child['status'],
                              result=(report or {}).get('content', child.get('error', '')),
                              data={'artifacts': [{k: a[k] for k in ('id', 'title', 'path', 'mime')} for a in artifacts]})
    return json.dumps({'reports': result, 'failed_to_start': failed, 'task_ids': task_ids,
                       'next_step': 'Inspect the actual deliverables and run appropriate checks. Fix or reassign incomplete work before final handoff.'})


def finish(store, run, chat):
    recipient = run.get('report_to')
    if not recipient:
        return
    messages = [m for m in store.messages(chat['id']) if m.get('run_id') == run['id'] and m['role'] == 'assistant' and not m.get('tool_calls')]
    content = '\n\n'.join(m.get('content', '') for m in messages)
    report = {'id': run['id'], 'run_id': run['id'], 'chat_id': chat['id'], 'worker_bot_id': run['bot_id'],
              'orchestrator_id': recipient, 'parent_run_id': run.get('parent_run_id', ''),
              'status': run['status'], 'content': content, 'error': run.get('error', ''), 'created': time.time()}
    store.put('reports', report)
    run['report_id'] = report['id']
    store.event(run['id'], 'report_delivered', {'orchestrator_id': recipient, 'report_id': report['id']})
