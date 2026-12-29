"use strict";
// This program runs inside a disposable, offline Node image. No external test framework.
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const hash = text => crypto.createHash("sha256").update(String(text)).digest("hex");
const item = JSON.parse(fs.readFileSync("input.json", "utf8"));
let stage = "load";
const result = {suite: {run: 0, failed: 0}, contract: []};
function problem(err) {
    return {stage, name: err.name, code: err.code || null, hash: hash(err.message),
            module: err.code === "MODULE_NOT_FOUND" ? (err.message.match(/module '([-./@\w]+)'/) || [])[1] : undefined};
}
global.describe = (_, callback) => callback();
global.it = (name, callback) => {
    result.suite.run++;
    try {
        if (callback()?.then) throw new Error("Async tests unsupported");
    } catch (err) {
        result.suite.failed++;
        if (!result.suite.first) result.suite.first = {...problem(err), key: hash(name)};
        if (err.name !== "AssertionError" && err.code !== "ERR_ASSERTION") {
            const rejected = new RegExp('Configuration for rule "(?:rule-to-test/)?'+item.rule+'" is invalid:\\s+\\S').test(err.message);
            if (stage === "upstream" && err.name === "Error" && rejected) {
                result.suite.optionErrors = (result.suite.optionErrors || 0) + 1;
                result.suite.schemaProof ??= hash(err.message);
            } else {
                result.suite.nonAssertion ??= problem(err);
            }
        }
    }
};
function load(filename) { return require(path.resolve(filename)); }
function check(spec) {
    stage = "engine";
    const version = item.major;
    const legacy = version <= 3 || (!fs.existsSync("lib/linter.js") && !fs.existsSync("lib/linter"));
    const entry = legacy ? load("lib/eslint.js") : load("lib/linter");
    const Linter = entry.Linter || entry;
    const linter = legacy ? entry : new Linter({configType:"eslintrc"});
    if (legacy && linter.reset) linter.reset();
    const parserOptions = {
        ecmaVersion: spec.es || ({2:6,3:8,4:8,5:9,6:10,7:11,8:13,9:14})[version],
        sourceType: spec.module ? "module" : "script",
        ecmaFeatures: {jsx: true, ...(spec.features || {})}
    };
    const config = {rules:{[item.rule]:[2, ...(spec.opts || [])]}};
    if (version <= 1) {
        config.env = {es6:true};
        config.ecmaFeatures = {jsx:true, modules:Boolean(spec.module), arrowFunctions:true,
             blockBindings:true, classes:true, destructuring:true, templateStrings:true,
             objectLiteralShorthandMethods:true, objectLiteralShorthandProperties:true,
             generators:true, forOf:true, objectLiteralComputedProperties:true};
    } else config.parserOptions = parserOptions;
    if (spec.env) config.env = {[spec.env]:true};
    stage = "contract";
    const diags = linter.verify(spec.code, config);
    if (diags.some(x => x.fatal || x.ruleId !== item.rule ||
            /Definition for rule/.test(x.message))) {
        result.contract.push({error:"parse/config", hash: hash(JSON.stringify(diags))});
        return;
    }
    const match = diags[0];
    const output = {};
    if ("count" in spec) output.count = diags.length;
    if ("line" in spec) output.line = match?.line ?? null;
    if ("column" in spec) output.column = match?.column ?? null;
    if ("endColumn" in spec) output.endColumn = match?.endColumn ?? null;
    if ("contains" in spec) output.contains = Boolean(match?.message.includes(spec.contains));
    if ("suggestions" in spec) output.suggestions = match?.suggestions?.length ?? 0;
    if ("fix" in spec) {
        const fix = match?.fix;
        const text = fix ? spec.code.slice(0,fix.range[0])+fix.text+spec.code.slice(fix.range[1]) : null;
        output.fix = text === null ? null : hash(text);
    }
    const pass = Object.entries(output).every(([key,v]) => {
        if (key === "fix" && spec.fix !== null) return v === hash(spec.fix);
        if (key === "contains") return v;
        return spec[key] === v;
    });
    result.contract.push({pass, output});
}
try {
    for (const spec of item.vectors) check(spec);
    if (item.suite) {
        stage = "upstream";
        load(item.suite);
    }
} catch (err) {
    result.error = problem(err);
}
process.stdout.write("\nRESULT:"+JSON.stringify(result)+"\n");
