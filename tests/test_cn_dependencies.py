"""Ограниченный ESM-анализ, неопределённые входы и контрфактическая проверка."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_next.dependencies import propose
from continuum_next.dependency_ast import Unknown
from continuum_next.dependency_basis import counterfactual
from continuum_next.dependency_ci import test_links as links_for_test
from continuum_next.dependency_text import text_proposals
from continuum_next.ledger import Ledger, canonical
from experiments.cn_dependencies_text import run

AST = all(importlib.util.find_spec(m) for m in ("tree_sitter", "tree_sitter_javascript", "tree_sitter_typescript"))
SCOPE = dict(version="v1", conditions="local")
TARGET = dict(module="app.ts", export="read", argument=0, input="GET /entries 200 application/json")


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def put(self, module, code):
        path = self.root / module
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8", newline="\n")

    def test_ast_unavailable_is_not_a_guessed_projection(self):
        self.put("app.ts", "export const read = r=>r.value")
        with patch("continuum_next.dependency_ast._language", side_effect=Unknown("ast_unavailable")):
            result = propose(self.root, TARGET, **SCOPE)
        self.assertEqual(result["issues"], ["ast_unavailable"])
        self.assertIsNone(result["projection"])
        self.assertFalse(result["recorded"])

    def test_invalid_module_arguments_and_ambiguous_routes(self):
        with self.assertRaisesRegex(ValueError, "sensitive input"):
            propose(self.root, dict(TARGET, module=".env.ts"), **SCOPE)
        for module in ("../outside.js", "/absolute.ts", "D:/x.ts", ".git/f.ts", "x:y.js", "a\\x.ts"):
            with self.subTest(module=module):
                self.assertEqual(propose(self.root, dict(TARGET, module=module), **SCOPE)["issues"],
                                 ["outside_project"])
        for value in (True, -1, 100):
            with self.assertRaises(ValueError):
                propose(self.root, dict(TARGET, argument=value), **SCOPE)
        for route in ("GET /x|/y 200 application/json", ["GET /x 200 application/json", TARGET["input"]], None):
            self.assertEqual(propose(self.root, dict(TARGET, input=route), **SCOPE)["issues"], ["ambiguous_operation"])

    @unittest.skipUnless(AST, "install the ast extra")
    def test_ts_imports_reexports_aliases_shadowing_cycles_and_digest(self):
        self.put("app.ts", "export { view as read } from './lib/view';")
        self.put("lib/view.ts", "import {select as project} from '../select.mjs';\n"
                 "const payload = (x:R) => x.incorrect;\n"
                 "export function view(row:R):number {const {actual:payload, other} = row;return project(payload)}")
        self.put("select.mjs", "import {read} from './app.ts';\nexport const select = x => x['value'];")
        first = propose(self.root, TARGET, **SCOPE)
        self.assertTrue(first["requires_resolution_check"])
        self.assertEqual(first["projection"]["property"], ["actual", "value"])
        self.assertEqual(set(first["projection"]["files"]), {"app.ts", "lib/view.ts", "select.mjs"})
        self.assertEqual(first["edges"][0]["site"]["line"], 2)
        self.assertEqual(first["edges"][0]["site"]["path"], "select.mjs")
        self.assertEqual(first["edges"][0]["relation"], "requires")
        self.assertEqual(first, propose(self.root, TARGET, **SCOPE))
        self.put("other.ts", "export const read = r=>r.other")
        self.assertEqual(first, propose(self.root, TARGET, **SCOPE))
        self.assertNotEqual(first["digest"], propose(self.root, TARGET, conditions="stage", version="v1")["digest"])
        self.put("select.mjs", "export const select = x => x.changed;")
        changed = propose(self.root, TARGET, **SCOPE)
        self.assertNotEqual(first["digest"], changed["digest"])
        self.assertEqual(changed["projection"]["property"], ["actual", "changed"])
        self.put("lib/view.mjs", "export function view(r){return r.shadow}")
        self.assertEqual(propose(self.root, TARGET, **SCOPE)["issues"], ["ambiguous_import"])

    @unittest.skipUnless(AST, "install the ast extra")
    def test_function_and_destructuring_forms(self):
        for code in (
                "export function read(x:R){return x.payload.n}",
                "export const read=({payload: {n}}: R)=>n",
                "const fn=x => x['payload']['n']; export { fn as read }",
                "const fn=(x:R) => (x.payload as T).n!; export const read=fn",
                "export const read=function({payload:r}){const {n:value}=r; return value;}",
                "function read(x:R){return x.payload.n} export {read}"):
            self.put("app.ts", code)
            with self.subTest(code=code):
                self.assertEqual(propose(self.root, TARGET, **SCOPE)["projection"]["property"], ["payload", "n"])
        self.put("app.ts", "export default (ignored:R, arg:R) => arg.other")
        entry = dict(TARGET, export="default", argument=1)
        self.assertEqual(propose(self.root, entry, **SCOPE)["projection"]["property"], ["other"])
        self.assertIsNone(propose(self.root, dict(entry, argument=0), **SCOPE)["projection"])

    @unittest.skipUnless(AST, "install the ast extra")
    def test_module_evaluation_distinguishes_eager_reads_from_live_bindings(self):
        target = dict(TARGET, module="view.mjs")
        self.put("view.mjs", "import {get} from './impl.mjs'; export const read=get;")
        for intermediary in ("export {read as f} from './view.mjs';", "export * from './view.mjs';"):
            self.put("barrel.mjs", intermediary)
            imported = "f" if " as f" in intermediary else "read"
            prefix = f"import {{{imported} as reflect}} from './barrel.mjs';"
            getter = "export function get(row){return row.value}"
            for eager in ("const unused=reflect;", "export default reflect;"):
                self.put("impl.mjs", prefix + eager + getter)
                result = propose(self.root, target, **SCOPE)
                self.assertEqual(result["issues"], ["uninitialized_import"])
                self.assertFalse(result["edges"])
            self.put("impl.mjs", prefix + "export const delayed=x=>reflect(x);" + getter)
            self.assertEqual(propose(self.root, target, **SCOPE)["projection"]["property"], ["value"])
        self.put("view.mjs", "import './impl.mjs'; export default x=>x.value;")
        self.put("impl.mjs", "import f from './view.mjs'; const unused=f;")
        self.assertEqual(propose(self.root, dict(target, export="default"), **SCOPE)["issues"],
                         ["uninitialized_import"])
        self.put("view.mjs", "import './impl.mjs'; export default function read(x){return x.value}")
        self.assertEqual(propose(self.root, dict(target, export="default"), **SCOPE)["projection"]["property"],
                         ["value"])
        self.put("view.mjs", "import {get} from './impl.mjs'; export const read=get;")
        self.put("impl.mjs", "export const get=x=>x.quantity;")
        self.assertEqual(propose(self.root, target, **SCOPE)["projection"]["property"], ["quantity"])
        self.put("view.mjs", "import {get} from './impl.mjs' with {type:'json'}; export const read=get;")
        self.assertEqual(propose(self.root, target, **SCOPE)["issues"], ["unsupported_import_attributes"])

    @unittest.skipUnless(AST, "install the ast extra")
    def test_unsupported_syntax_does_not_authorize_output(self):
        self.put("s.ts", "export const other = r => r.ok")
        cases = {
            "export const read = x=>x[key]": "dynamic_key",
            "export const read = x=>x.a+1": "unsupported_expression",
            "export const read = async x=>x.a": "unsupported_function",
            "export const read = x=>flag ? x.a : x.b": "unsupported_expression",
            "import(name); export const read=x=>x.a": "dynamic_import",
            "import {missing} from './s'; export const read=x=>x.a": "unresolved_symbol",
            "export {absent}; export const read=x=>x.a": "unresolved_symbol",
            "export {read} from './absent'": "missing_module",
            "export {read} from '../escape.ts'": "outside_project",
            "export function read(x){x.a=0; return x.a}": "unsupported_control_flow",
            "export function read(x){ const q=x.other.bad; return x.a}": "unrelated_dereference",
            "export const read=x=>x.a; export const read=x=>x.b": "ambiguous_binding",
            "export function read(x){return x.}": "parse_error",
            "export function read(x){return read(x)}": "unsupported_function",
            "function f(x){return x.a} export const read='f';": "unresolved_symbol",
            "function f(x){return x.a} export function read(x){const q=f(x); const f=x.a;return q}":
                "forward_initializer",
        }
        for code, issue in cases.items():
            self.put("app.ts", code)
            with self.subTest(code=code):
                response = propose(self.root, TARGET, **SCOPE)
                self.assertEqual(response["issues"], [issue])
                self.assertFalse(response["edges"])
                self.assertIsNone(response["projection"])

    @unittest.skipUnless(AST, "install the ast extra")
    def test_static_test_call_not_same_named_other_module_or_shadow(self):
        self.put("app.ts", "export const read = x=>x.weight")
        self.put("other.ts", "export const read = x=>x.weight")
        header = ("import {it as example} from 'node:test';import {read as f} from './app';"
                  "import {read as g} from './other';")
        self.put("suite.mjs", header + "example('one',()=>f({})); example('two',()=>g({}));")
        result = links_for_test(self.root, TARGET, ["suite.mjs"], **SCOPE)
        edge, = result["edges"]
        self.assertEqual(edge["to"], {"test": "one", "path": "suite.mjs"})
        self.assertEqual(edge["relation"], "related")
        self.put("suite.mjs", header + "example('shadow',()=>{const f=g; f({})})")
        result = links_for_test(self.root, TARGET, ["suite.mjs"], **SCOPE)
        self.assertFalse(result["edges"])
        self.assertEqual(result["issues"], ["test_may_shadow_import"])

    @unittest.skipUnless(AST, "install the ast extra")
    def test_registration_requires_stable_import_resolution(self):
        from continuum_next.contracts import preview

        schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer", "minimum": 0}}}
        response = {"description": "item", "content": {"application/json": {"schema": schema}}}
        self.put("openapi.json", json.dumps({"openapi": "3.1.0", "info": {"title": "Items", "version": "1"},
                                             "paths": {"/entries": {"get": {"responses": {"200": response}}}}}))
        self.put("read.ts", "export const read = r => r.n")
        target = dict(TARGET, id="entry")
        self.put("app.ts", "export {read} from './read'")
        unpinned = preview(self.root, [target])
        self.assertTrue(unpinned["groups"]["entry"]["analysis"]["requires_resolution_check"])
        self.assertFalse(unpinned["ready"])
        self.put("app.ts", "export {read} from './read.ts'")
        self.assertTrue(preview(self.root, [target])["ready"])


class BasisTest(unittest.TestCase):
    def test_required_depth_and_independent_support_preserved(self):
        ledger = Ledger()
        parent = None
        for key in ("schema", "dto", "view", "release"):
            ledger.publish([dict(kind="claim", id=key, text=key, requires=[parent] if parent else []),
                            dict(kind="evidence", id="obs-" + key, claim=key, stance="supports",
                                 source=key, text="ok", conditions="local", version="bytes-1")], "a", 1)
            parent = key
        packet = ledger.packet({"version": "v1"})
        prior = canonical(packet)
        lost = counterfactual(packet, "release", without="schema", **SCOPE)
        self.assertTrue(lost["before"])
        self.assertFalse(lost["after"])
        self.assertEqual(lost["path"], ["release", "view", "dto", "schema"])
        self.assertEqual(canonical(packet), prior)
        for env in ("stage", "local"):
            ledger.publish([dict(kind="evidence", id="extra-" + env, claim="schema", stance="supports",
                                 source="mirror-" + env, text="ok", conditions=env, version="bytes-2")], "b", 2)
            result = counterfactual(ledger.packet({"version": "v1"}), "release", without="schema", **SCOPE)
            self.assertEqual(result["after"], env == "local")
        with self.assertRaisesRegex(ValueError, "complete handoff"):
            counterfactual(dict(packet, next_offset=1), "release", without="schema", **SCOPE)
        with self.assertRaisesRegex(ValueError, "forward"):
            counterfactual(dict(packet, claims=packet["claims"][::-1]), "release", without="schema", **SCOPE)

    def test_text_suggestions_do_not_accept_invalid_references_or_publish(self):
        def review(links, mode="model"):
            return text_proposals("A requires B.\nC related to B.", ["A", "B", "C"], mode=mode,
                                  model=lambda _: json.dumps({"links": links}), **SCOPE)

        link = dict(source="A", target="B", line=1, relation="requires")
        response = review([link])
        self.assertFalse(response["recorded"])
        self.assertFalse(response["edges"][0]["auto_eligible"])
        for rows in ([dict(link, target="C")], [dict(link, line=2)], [dict(link, line=True)],
                     [dict(link, relation="conclude")], [dict(link, target="X")], [link, link]):
            self.assertEqual(review(rows)["issues"], ["invalid_response"])
        conflict = review([dict(link, relation="support")], mode="hybrid")
        self.assertEqual(conflict["issues"], ["conflicting_relation"])
        self.assertEqual([edge["from"] for edge in conflict["edges"]], ["C"])

    def test_no_cost_recount_rejects_missing_or_incompatible_rows(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "results"
            first = run(folder)
            self.assertEqual(first, run(folder, recount=True))
            self.assertEqual(first, run(folder, resume=True))
            path = folder / "e2-001.json"
            row = json.loads(path.read_text(encoding="utf-8"))
            row["assignment"] = "e2-002"
            path.write_text(json.dumps(row), encoding="utf-8")
            with self.assertRaises(ValueError):
                run(folder, recount=True)
            path.unlink()
            with self.assertRaises(ValueError):
                run(folder, recount=True)
