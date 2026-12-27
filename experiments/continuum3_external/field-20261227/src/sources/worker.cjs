'use strict';

// Один запрос = один новый запуск выбранных функций. Кэш require хранит только код.
const readline = require('node:readline');

function invoke(family, library, { call, args, kwargs }) {
  if (Object.keys(kwargs).length !== 0) throw new Error('Unsupported kwargs');
  if (family === 'pluralize') {
    if (call === 'singular') return library.singular(...args);
    if (call === 'plural') return library.plural(...args);
  }
  if (family === 'slugify' && call === 'slugify') return library(...args);
  if (family === 'TinyColor') {
    if (call === 'rgb') return library(...args).toRgbString();
    if (call === 'mix') return library.mix(...args).toRgbString();
    if (call === 'spin') return library(args[0]).spin(args[1]).toRgbString();
    if (call === 'hex') return library(...args).toHexString();
  }
  throw new Error('Unknown source function');
}

forEachLine();
function forEachLine() {
  const lines = readline.createInterface({ input: process.stdin, terminal: false });
  lines.on('line', line => {
    try {
      const { family, path, inputs } = JSON.parse(line);
      const library = require(path);
      const values = inputs.map(input => invoke(family, library, input));
      process.stdout.write(JSON.stringify({ values }) + '\n');
    } catch (error) {
      process.stdout.write(JSON.stringify({ error: error.message }) + '\n');
    }
  });
}
