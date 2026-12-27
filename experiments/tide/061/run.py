import ast
import json
from collections import Counter
from pathlib import Path


def trees():
    for path in sorted(Path('continuum_next').glob('*.py')):
        yield path.stem, ast.parse(path.read_text('utf-8'))


def calls():
    for file, tree in trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
                name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
                if node.keywords and all(k.arg for k in node.keywords):
                    yield file, name, node


def vote(rows):
    return Counter(rows).most_common(1)[0][0] if rows else None


def measure():
    rows = []
    for file, name, node in calls():
        fields = [k.arg for k in node.keywords]
        for i in range(1, len(fields)-1):
            rows.append((file, (name, i), (fields[i-1], fields[i+1]), fields[i]))
    score = Counter(total=len(rows))
    for file, api, pair, target in rows:
        for index, key in [(1, api), (2, pair)]:
            answer = vote([r[-1] for r in rows if r[0] != file and r[index] == key])
            score[('api', 'pair')[index-1] + ('_hit' if answer == target else
                  '_miss' if answer else '_blank')] += 1
    return score


if __name__ == '__main__':
    print(json.dumps(measure()))
