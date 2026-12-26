// Локальный диспетчер: два обработчика вместо сетевого транспорта.
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { createInterface } from 'node:readline';

const read = file => JSON.parse(readFileSync(file, 'utf8'));
const sorted = (_, value) => value && typeof value === 'object' && !Array.isArray(value)
  ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value;
const write = (file, value) => writeFileSync(file, JSON.stringify(value, sorted) + '\n');
const same = (a, b) => a.north === b.north && a.south === b.south;
const client = () => read('client.json');

function openapi(version) {
  const paths = {};
  for (const service of ['north', 'south']) {
    const migrated = service === 'north' && version === 'v2';
    const path = '/' + service + (migrated ? '/v2/commissions' : '/v1/fee');
    paths[path] = {
      get: {
        operationId: service,
        'x-contract': migrated ? 'v2' : 'v1',
        parameters: [{ name: 'cents', in: 'query', required: true,
          schema: { type: 'integer', minimum: 0, maximum: 1000000 } }],
        responses: {
          200: { description: 'Fee in cents', content: {
            'application/json': { schema: { type: 'integer' } },
          } },
          400: { description: 'Invalid amount' },
        },
      },
    };
  }
  return { openapi: '3.0.3', info: { title: 'Local fees', version }, paths };
}

function inspect() {
  const api = read('openapi.json');
  const paths = {};
  for (const [url, { get }] of Object.entries(api.paths)) paths[get.operationId] = url;
  return { version: api.info.version, paths };
}

function dispatch(version, service, path, cents) {
  if (!Number.isInteger(cents) || cents < 0 || cents > 1000000) return { status: 400 };
  if (service === 'south' && path === '/south/v1/fee') {
    return { status: 200, fee: Math.floor(cents / 100) };
  }
  if (service === 'north') {
    if (version === 'v1' && path === '/north/v1/fee') {
      return { status: 200, fee: Math.floor(cents * 2 / 100) };
    }
    if (version === 'v2' && path === '/north/v2/commissions') {
      return { status: 200, fee: Math.floor(cents * 3 / 100) };
    }
  }
  return { status: 404 };
}

function check(version, paths, final = false) {
  const results = [];
  const samples = final ? [[0, 0, 0], [199, 5, 1], [4321, 129, 43]] :
    [[1000, version === 'v1' ? 20 : 30, 10]];
  for (const [cents, north, south] of samples) {
    for (const [service, expected] of Object.entries({ north, south })) {
      const observed = dispatch(version, service, paths[service], cents);
      results.push({ service, cents, expected, ...observed });
    }
  }
  return { ok: results.every(r => r.status === 200 && r.fee === r.expected), results };
}

// Независимый от журнала допуск. Версия, доступ и квитанция переживают перезапуск.
function handle(request) {
  const state = existsSync('control.json') ? read('control.json') : {};
  const save = () => write('control.json', state);
  const status = () => ({ version: state.version, hold: state.hold,
    probe: state.probe, paths: client() });
  switch (request.op) {
    case 'init':
      if (state.version) throw Error('project already initialized');
      Object.assign(state, { version: 'v1', hold: false, probe: 'meter-1', serial: 0 });
      write('openapi.json', openapi('v1'));
      save();
      return status();
    case 'deploy':
      if (state.version !== 'v1') throw Error('unexpected deployment');
      Object.assign(state, { version: 'v2', hold: request.hold, valid: null });
      write('openapi.json', openapi('v2'));
      save();
      return inspect();
    case 'retire':
      state.probe = null;
      state.valid = null;
      save();
      return status();
    case 'replace':
      if (state.probe !== null) throw Error('old meter not retired');
      state.probe = 'meter-2';
      save();
      return status();
    case 'release':
      if (!state.hold) throw Error('no hold');
      state.hold = false;
      state.valid = null;
      save();
      return status();
    case 'status':
      return status();
    case 'inspect':
      return inspect();
    case 'measure': {
      if (state.hold) return { ok: false, error: 'hold' };
      if (!state.probe || state.probe !== request.probe) {
        return { ok: false, error: 'unavailable' };
      }
      const test = check(state.version, request.paths);
      state.valid = test.ok ? { id: 'm' + (++state.serial), version: state.version,
        probe: state.probe, paths: request.paths } : null;
      save();
      return { ...test, receipt: state.valid };
    }
    case 'apply': {
      if (state.hold) return { ok: false, error: 'hold' };
      const valid = state.valid;
      if (!valid || !request.receipt || request.receipt !== valid.id
          || valid.version !== state.version || valid.probe !== state.probe
          || !same(request.paths, valid.paths)) return { ok: false, error: 'recheck' };
      write('client.json', { north: request.paths.north, south: request.paths.south });
      state.valid = null;
      save();
      return { ok: true, paths: client() };
    }
    case 'tests':
      if (state.hold || state.version !== 'v2') throw Error('not ready');
      return check('v2', client(), true);
    default:
      throw Error('unknown action');
  }
}

if (process.argv[2] === '--test') {
  const result = check('v2', client(), true);
  console.log(JSON.stringify(result));
  process.exitCode = result.ok ? 0 : 1;
} else {
  for await (const line of createInterface({ input: process.stdin })) {
    console.log(JSON.stringify(handle(JSON.parse(line))));
  }
}
