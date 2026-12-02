import re

TEXTS = ('persona', 'professional_persona', 'family_persona')


def anonymized(snapshot):
    # Older runs hold a dataset person whose texts open with "<name> 씨는". The name is deleted before it is sent, so no agent can say it.
    name = re.match(r'(\S+) 씨', snapshot['persona'])
    if name:
        names = '|'.join(map(re.escape, (name.group(1), name.group(1)[1:])))
        pattern = re.compile(rf'(?:{names}) 씨(?:는|가|를|와|의|에게|도)?\s*')
        for field in TEXTS:
            snapshot[field] = pattern.sub('', snapshot[field]).replace(name.group(1), '')
    return snapshot
