"""Build a phone-readable edition with deterministic timestamps and the original text."""
from podscribe.ai_postprocess import chunks


def clock(ms):
    seconds = int(ms) // 1000
    return f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}'


def sections(raw):
    turns, names = [], {}
    for s in raw['sentences'] or [{'text': raw['text'], 'begin_time': 0}]:
        speaker = s.get('speaker_id')
        label = '' if speaker is None else f'说话人 {names.setdefault(speaker, len(names)+1)}'
        start = s['begin_time']
        for part in chunks(s['text'], 460):
            if (turns and turns[-1]['speaker'] == label and start - turns[-1]['ms'] < 75000
                    and len(turns[-1]['text']) + len(part) <= 460):
                turns[-1]['text'] += part
            elif part.strip():
                turns.append({'ms': start, 'speaker': label, 'text': part})
    group, count = [], 0
    for turn in turns:
        if group and (count + len(turn['text']) > 2800 or len(group) >= 35
                      or turn['ms'] - group[0]['ms'] >= 600000):
            yield group
            group, count = [], 0
        group.append(turn)
        count += len(turn['text'])
    if group:
        yield group
