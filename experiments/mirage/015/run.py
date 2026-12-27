from collections import defaultdict
import ast
import json
import subprocess

source = subprocess.check_output(["git", "show", "3a726c1:continuum_next/mcp_server.py"])
tree = ast.parse(source.decode("utf8"))

shadows = {key: defaultdict(list) for key in ("length", "required", "echo")}
for fn in ast.walk(tree):
    if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("continuum_"):
        continue
    args = fn.args
    assert not (args.vararg or args.kwarg or args.kwonlyargs or args.posonlyargs)
    length = len(args.args)
    optional = len(args.defaults)
    silhouette = "!" * (length - optional) + "?" * optional
    shapes = [ast.dump(arg.annotation) for arg in args.args]
    echo = tuple(shapes.index(shape) for shape in shapes)
    for key, value in (("length", length), ("required", silhouette), ("echo", (silhouette, echo))):
        shadows[key][value].append(fn.name.removeprefix("continuum_"))


def summarize(groups):
    sizes = [len(g) for g in groups]
    return dict(total=sum(sizes), distinct=len(sizes), unique=sizes.count(1),
                worst=max(groups, key=len), ambiguous_pairs=sum(n * (n - 1) // 2 for n in sizes))


print(json.dumps({key: summarize(list(mapping.values())) for key, mapping in shadows.items()}))
