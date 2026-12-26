'use strict';

// В контейнер передаются только код снимка и аргументы, не ожидаемые ответы.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function environment() {
  const status = fs.readFileSync('/proc/self/status', 'utf8');
  const mounts = fs.readFileSync('/proc/self/mountinfo', 'utf8').split('\n');
  const root = mounts.find(line => line.split(' ')[4] === '/');
  const work = mounts.find(line => line.split(' ')[4] === '/work');
  const approved = new Set(['HOSTNAME', 'PATH', 'HOME', 'NODE_VERSION', 'YARN_VERSION']);
  return {
    node: process.version,
    uid: process.getuid(),
    capabilities: status.match(/^CapEff:\s+(\w+)/m)[1],
    interfaces: Object.keys(os.networkInterfaces()),
    no_new_privs: status.match(/^NoNewPrivs:\s+(\d+)/m)[1],
    seccomp: status.match(/^Seccomp:\s+(\d+)/m)[1],
    readonly: root.split(' ')[5].split(',').includes('ro'),
    work_tmpfs: work.includes(' - tmpfs ') && work.includes('noexec'),
    clean_env: Object.keys(process.env).every(key => approved.has(key)),
  };
}

function measure(lib, input) {
  switch (input.op) {
    case 'coerce':
      return lib.coerce(...input.args)?.version ?? null;
    case 'subset':
      return lib.subset(...input.args);
    case 'source': {
      const parent = new lib.Command().exitOverride().enablePositionalOptions();
      parent.option('--common <value>');
      if ('parent' in input) {
        if ('source' in input) parent.setOptionValueWithSource('common', input.parent, input.source);
        else parent.setOptionValue('common', input.parent);
      }
      const sub = parent.command('sub').exitOverride().option('--common <value>').action(() => {});
      parent.parse(input.args, { from: 'user' });
      return {
        value: sub.optsWithGlobals().common,
        source: sub.getOptionValueSourceWithGlobals('common'),
        local: sub.getOptionValueSource('common'),
      };
    }
    case 'values': {
      const cli = new lib.Command().exitOverride().allowExcessArguments().option(input.option)
        .option('--verbose');
      cli.parse(input.args, { from: 'user' });
      return { options: cli.opts(), args: cli.args };
    }
    default:
      throw new Error('unknown operation');
  }
}

async function main() {
  const isolation = environment();
  const { files, probes } = JSON.parse(fs.readFileSync(0, 'utf8'));
  process.chdir('/work');
  for (const [file, contents] of Object.entries(files)) {
    const target = path.resolve(file);
    if (!target.startsWith('/work/')) throw new Error('path outside work');
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, Buffer.from(contents, 'base64'), { flag: 'wx' });
  }
  const module = await import('file:///work/index.js');
  const lib = module.default ?? module;
  const values = probes.map(input => measure(lib, input));
  process.stdout.write(JSON.stringify({ isolation, values }));
}

main().catch(() => { process.exitCode = 1; });
