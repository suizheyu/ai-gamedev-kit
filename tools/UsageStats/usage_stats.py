# usage_stats.py — 统计本机 Claude Code 会话记录里，主会话 / 子 agent 各用了哪个模型、多少 token。
# 只读 ~/.claude/projects 下的 jsonl，只统计模型名和 token 数，不输出任何对话内容。
# 同一条回复流式写多行时按 message.id 去重。
# 用法：python -I usage_stats.py
import json, glob, os, collections, datetime as dt, sys

ROOT = os.path.expanduser('~/.claude/projects')
files = glob.glob(os.path.join(ROOT, '**', '*.jsonl'), recursive=True)
LONG = '\\\\?\\' if os.name == 'nt' else ''  # Windows 长路径前缀：部分记录路径超过 260 字符


def blank():
    return {'calls': 0, 'in': 0, 'cache_w': 0, 'cache_r': 0, 'out': 0}


by_kind_model = collections.defaultdict(blank)
runs = []
first_ts = last_ts = None

for f in files:
    sub = os.sep + 'subagents' + os.sep in f or '/subagents/' in f
    seen = set()
    run = {'models': collections.Counter(), 'tok': 0, 'calls': 0, 't0': None, 't1': None}
    with open(LONG + os.path.abspath(f), encoding='utf-8', errors='replace') as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            ts = o.get('timestamp')
            if ts:
                t = dt.datetime.fromisoformat(ts.replace('Z', '+00:00'))
                run['t0'] = run['t0'] or t
                run['t1'] = t
                first_ts = min(first_ts, t) if first_ts else t
                last_ts = max(last_ts, t) if last_ts else t
            m = o.get('message') or {}
            u = m.get('usage')
            if o.get('type') != 'assistant' or not u or m.get('id') in seen:
                continue
            seen.add(m.get('id'))
            model = m.get('model', '?')
            if model.startswith('<'):
                continue
            k = by_kind_model[('subagent' if sub else 'main', model)]
            k['calls'] += 1
            k['in'] += u.get('input_tokens') or 0
            k['cache_w'] += u.get('cache_creation_input_tokens') or 0
            k['cache_r'] += u.get('cache_read_input_tokens') or 0
            k['out'] += u.get('output_tokens') or 0
            run['models'][model] += 1
            run['calls'] += 1
            run['tok'] += sum(u.get(x) or 0 for x in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens'))
    if sub and run['calls']:
        runs.append(run)

if not first_ts:
    sys.exit('no records under ' + ROOT)
total = sum(k['in'] + k['cache_w'] + k['cache_r'] + k['out'] for k in by_kind_model.values())
print(f'range {first_ts:%Y-%m-%d} ~ {last_ts:%Y-%m-%d}  files {len(files)}  subagent runs {len(runs)}  total tokens {total/1e8:.1f} x1e8')
print(f'\n{"kind":9} {"model":22} {"turns":>7} {"tokens(M)":>10} {"share":>6} {"cache-read":>10}')
for (kind, model), k in sorted(by_kind_model.items(), key=lambda x: -(x[1]['in'] + x[1]['cache_w'] + x[1]['cache_r'] + x[1]['out'])):
    tot = k['in'] + k['cache_w'] + k['cache_r'] + k['out']
    print(f'{kind:9} {model:22} {k["calls"]:>7} {tot/1e6:>10.1f} {tot/total:>6.1%} {k["cache_r"]/max(tot, 1):>10.0%}')

print('\nper subagent run, grouped by main model (median)')
grp = collections.defaultdict(list)
for r in runs:
    grp[r['models'].most_common(1)[0][0]].append(r)
med = lambda a: sorted(a)[len(a) // 2] if a else 0
for model, rs in sorted(grp.items(), key=lambda x: -len(x[1])):
    durs = [(r['t1'] - r['t0']).total_seconds() / 60 for r in rs if r['t0'] and r['t1']]
    print(f'{model:22} runs {len(rs):>4}  tokens {med([r["tok"] for r in rs])/1e4:>7.1f}e4  turns {med([r["calls"] for r in rs]):>4}  minutes {med(durs):>5.1f}')
