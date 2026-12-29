"use strict";
// This program runs only inside the disposable offline container.
// Worker entry is this fixed source, never fixture text.
function isolate() {
    const {parentPort, workerData: w} = require("node:worker_threads");
    const vm = require("node:vm");
    const path = require("node:path").posix;
    let stage = "start";
    let contextTag = "";

    function context() {
        return vm.createContext(Object.create(null), {codeGeneration: {strings: false, wasm: false}});
    }
    function check(ok, reason) {
        if (!ok) {
            const error = new Error();
            error.reason = reason;
            throw error;
        }
    }
    function host(ts, files, options) {
        const cache = new Map();
        const key = name => path.resolve("/", name);
        const exists = name => Object.hasOwn(files, key(name));
        return {
            getSourceFile(name, languageVersion) {
                if (!exists(name)) return undefined;
                const f = key(name);
                if (!cache.has(f)) cache.set(f, ts.createSourceFile(f, files[f], languageVersion, true));
                return cache.get(f);
            },
            getDefaultLibFileName: () => "/lib.es5.d.ts",
            getCurrentDirectory: () => "/",
            getCanonicalFileName: name => name,
            useCaseSensitiveFileNames: () => true,
            getNewLine: () => "\n",
            getDirectories: () => [],
            directoryExists: name => key(name) === "/" || Object.keys(files).some(s => s.startsWith(key(name) + "/")),
            fileExists: exists,
            readFile: name => exists(name) ? files[key(name)] : undefined,
            writeFile: () => check(false, "write_disallowed"),
        };
    }

    function compileChecker() {
        stage = "bootstrap";
        const box = context();
        box.module = {exports: {}};
        box.exports = box.module.exports;
        vm.runInContext(w.bootstrap, box, {filename: "bootstrap.js", timeout: 30000});
        const ts = box.module.exports;
        check(ts.version === "5.7.2", "unexpected_bootstrap");

        stage = "checker_syntax";
        const options = {
            target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, noLib: true,
            types: [], noCheck: true, noEmitOnError: false, noEmitHelpers: false,
            removeComments: true, preserveConstEnums: true, useDefineForClassFields: false,
        };
        // This graph contains checker sources ONLY. Check inspector-generated counters too.
        const files = w.checker;
        const names = Object.keys(files);
        check(names.every(n => /^\/src\/compiler\/[\w./-]+\.ts$/.test(n) && !n.includes("..") &&
            !/\/(?:tsc|executeCommandLine)\.ts$/.test(n)), "bad_checker_path");
        const program = ts.createProgram(names, options, host(ts, files, options));
        const syntax = program.getSyntacticDiagnostics();
        if (syntax.length) {
            contextTag = "ts" + syntax[0].code;
            check(false, "checker_syntax");
        }
        check(program.getSourceFiles().length === names.length, "checker_graph");
        const outputs = {};
        stage = "checker_prepare";
        const result = program.emit(undefined, (name, text) => {
            check(/^\/src\/compiler\/[\w./-]+\.js$/.test(name) && !name.includes(".."), "bad_module_output");
            outputs[name] = text;
        });
        check(!result.emitSkipped && !result.diagnostics.length, "checker_not_prepared");
        check(Object.keys(outputs).length === names.length, "checker_size");
        return outputs;
    }

    function loadChecker() {
        stage = "load_checker";
        const env = context();
        const scripts = w.modules;
        if (!w.modern) {
            for (const n of w.order) {
                check(Object.hasOwn(scripts, n), "legacy_module");
                contextTag = path.basename(n);
                vm.runInContext(scripts[n], env, {filename: n});
            }
            return env.ts;
        }
        const cache = new Map();
        function load(n) {
            if (cache.has(n)) return cache.get(n);
            check(Object.hasOwn(scripts, n) && n.startsWith("/src/compiler/"), "nonlocal_module");
            const exports = {};
            cache.set(n, exports);
            contextTag = path.basename(n);
            const init = vm.runInContext("(function(exports,require){\n" + scripts[n] + "\n})", env, {filename:n});
            init(exports, spec => {
                check(/^\.\.?\//.test(spec), "external_module");
                const relative = spec.endsWith(".js") ? spec : spec + ".js";
                return load(path.resolve(path.dirname(n), relative));
            });
            return exports;
        }
        return load("/src/compiler/_namespaces/ts.js");
    }

    function inspect(ts, test) {
        const input = Object.fromEntries(Object.entries(test.files).map(([name, text]) => ["/" + name, text]));
        check(Object.keys(input).every(n => /^\/[\w.-]+\.[jt]sx?$/.test(n)), "input_path");
        const target = test.options.target || "ESNext";
        const options = {
            ...test.options,
            target: ts.ScriptTarget[target], module: ts.ModuleKind.CommonJS,
            noEmit: true, noLib: true, types: [], skipLibCheck: true, noResolve: false
        };
        check(typeof options.target === "number", "unsupported_target");
        let checker;
        let sources;
        let errors = [];
        if (test.phase === "parse") {
            sources = Object.keys(input).map(n => ts.createSourceFile(n, input[n], options.target, true));
            for (const f of sources) errors.push(...f.parseDiagnostics);
        } else {
            check(test.phase === "semantic", "unknown_phase");
            const all = {...w.libs, ...input};
            const p = ts.createProgram(Object.keys(all), options, host(ts, all, options));
            check(!p.getGlobalDiagnostics().length, "global_diagnostics");
            check(!p.getOptionsDiagnostics().length, "options_diagnostics");
            sources = Object.keys(input).map(n => p.getSourceFile(n));
            check(sources.every(Boolean), "missing_input");
            for (const f of sources) {
                errors.push(...p.getSyntacticDiagnostics(f));
                errors.push(...p.getSemanticDiagnostics(f));
            }
            checker = p.getTypeChecker();
        }
        check(errors.length < 500 && errors.every(e => sources.includes(e.file)), "unscoped_diagnostic");
        const diagnostics = errors.map(e => {
            const lc = ts.getLineAndCharacterOfPosition(e.file, e.start);
            return [e.code, lc.line + 1, lc.character + 1, e.length];
        }).sort((a,b) => a[0]-b[0] || a[1]-b[1] || a[2]-b[2] || a[3]-b[3]);
        const syntax = Object.fromEntries(Object.keys(test.syntax).map(key => [key, 0]));
        const types = {};
        const tokens = new Set();
        const identifiers = {};
        function visit(node) {
            for (const kind of Object.keys(syntax)) {
                check(typeof ts.SyntaxKind[kind] === "number", "unknown_syntax_kind");
                if (node.kind === ts.SyntaxKind[kind]) syntax[kind]++;
            }
            if (node.kind === ts.SyntaxKind.Identifier) {
                const name = ts.idText(node);
                tokens.add(name);
                if (Object.hasOwn(test.types, name)) {
                    types[name] = checker.typeToString(checker.getTypeAtLocation(node));
                }
            }
            ts.forEachChild(node, visit);
        }
        for (const source of sources) visit(source);
        for (const id of Object.keys(test.identifiers)) {
            identifiers[id] = [ts.isIdentifierText(id, options.target), tokens.has(id)];
        }
        const spans = test.spans.map(([code, value]) => errors.some(e =>
            e.code === code && e.file.text.slice(e.start, e.start + e.length) === value));
        return {diagnostics, types, syntax, spans, identifiers};
    }

    try {
        if (w.action === "build") {
            parentPort.postMessage({modules:compileChecker()});
        } else {
            const ts = loadChecker();
            stage = "check_api";
            contextTag = "";
            check(typeof ts?.createProgram === "function" && typeof ts.createSourceFile === "function",
                  "missing_api");
            check(typeof ts.version === "string" && ts.version.startsWith(w.version + "."), "checker_version");
            const observations = {};
            for (const [label, test] of Object.entries(w.tests)) {
                stage = "inspect_" + label;
                observations[label] = inspect(ts, test);
            }
            parentPort.postMessage({version:ts.version, observations});
        }
    } catch (error) {
        const top = String(error?.stack || "").split("\n").find(s => /\/src\/compiler\/[\w.-]+\.js:\d+/.test(s));
        const site = top?.match(/\/src\/compiler\/[\w.-]+\.js:\d+/)?.[0] || null;
        const classification = (String(error?.message || "").match(/^[\w$.]+ is (?:not defined|not a function)/) || [])[0] || null;
        parentPort.postMessage({
            infra: {stage, kind:error?.name || "Error", reason:error?.reason || "unexpected",
                    site, classification, contextTag}
        });
    }
}

async function run(payload) {
    const {Worker} = require("node:worker_threads");
    const {gunzipSync} = require("node:zlib");
    const {createHash} = require("node:crypto");
    const data = JSON.parse(gunzipSync(Buffer.from(payload, "base64")));
    const start = Date.now();
    async function worker(workerData) {
        const instance = new Worker("(" + isolate.toString() + ")()", {
            eval: true, workerData, resourceLimits:{maxOldGenerationSizeMb: 900},
        });
        let timer;
        try {
            return await new Promise(resolve => {
                timer = setTimeout(() => resolve({infra:{stage:workerData.action,reason:"step_timeout"}}), 75000);
                instance.once("message", resolve);
                instance.once("error", () => resolve({infra:{stage:workerData.action,reason:"worker_error"}}));
                instance.once("exit", () => resolve({infra:{stage:workerData.action,reason:"early_exit"}}));
            });
        } finally {
            clearTimeout(timer);
            await instance.terminate();
        }
    }
    const results = [];
    for (const [name, overlay] of Object.entries(data.alternatives)) {
        const build = await worker({action:"build", checker:{...data.checker,...overlay}, bootstrap:data.bootstrap});
        if (build.infra) {
            results.push({name, infra:build.infra});
            continue;
        }
        const prepared = createHash("sha256").update(JSON.stringify(build.modules)).digest("hex");
        const trials = [];
        for (let j = 0; j < data.repeats; j++) {
            trials.push(await worker({action:"test", modules:build.modules, modern:data.modern,
                order:data.order, version:data.version, tests:data.tests, libs:data.libs}));
        }
        results.push({name, prepared, trials});
    }
    process.stdout.write(JSON.stringify({version:process.version, results, ms:Date.now()-start}) + "\n");
}
