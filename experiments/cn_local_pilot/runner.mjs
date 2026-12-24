// Узкая обвязка для заранее проверенных синхронных примеров; не реализация Vitest.
import assert from 'node:assert/strict';
const tests = [];
export function describe(_n, run) { run(); }
export function it(_n, run) { tests.push(run); }
describe.each = (list) => (_n, run) => {
    list.forEach(row => run(...(Array.isArray(row) ? row : [row])));
};
it.each = (list) => (_n, run) => {
    list.forEach(row => it(_n, () => run(...(Array.isArray(row) ? row : [row]))));
};
export function expect(actual) {
    return {
        toEqual: expected => assert.deepStrictEqual(actual, expected),
        toBe: expected => assert.strictEqual(actual, expected),
        toBeUndefined: () => assert.strictEqual(actual, undefined),
        toMatchObject: expected => assert.partialDeepStrictEqual(actual, expected)
    };
}
process.once('beforeExit', () => {
    const n = tests.length;
    const split = Math.floor(n/2);
    const mode = process.argv[2];
    const range = mode === 'a' ? [0,split] : mode === 'b' ? [split,n] : [0,n];
    const outcomes = tests.slice(...range).map(fn => {
        try {
            if (fn() !== undefined) throw new Error("expected synchronous case");
            return true;
        } catch(e) {
            if (e instanceof assert.AssertionError) return false;
            throw e;
        }
    });
    console.log(JSON.stringify(outcomes));
});
