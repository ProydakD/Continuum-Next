'use strict';

// Открытый контрольный стенд. Выбор датчика передаётся до выдачи наблюдения.
const [mode, port] = process.argv.slice(2);
const oldFee = require('./tariff.cjs');

const border = (fee, main, isle) => [
  ['main', main, 0], ['main', main + 1, 0],
  ['isle', isle, 0], ['isle', isle + 1, 0],
].map(input => [...input, fee(...input)]);
const rounding = fee => [1, 5, 6].map(km => ['main', 1, km, fee('main', 1, km)]);

function read() {
  switch (mode) {
    case 'scale':
      return {generation: 7, port: 'ember', rows: border(oldFee, 500, 500)};
    case 'odometer':
      return {generation: 7, port: 'ember', rows: rounding(oldFee)};
    case 'sandbox':
      return {generation: 7, port: 'jade',
        rows: border((_zone, g) => g <= 580 ? 100 : 160, 580, 580)};
    case 'ledger':
    case 'renew': {
      if (port !== 'cobalt') return null;
      const fee = (zone, g, km) => (g > (zone === 'main' ? 640 : 470) ? 160 : 100)
        + Math.ceil(km / 5);
      return {generation: 9, port, rows: [...border(fee, 640, 470), ...rounding(fee)]};
    }
    case 'distance':
      if (port !== 'cobalt') return null;
      return {generation: 9, port, rows: rounding((_zone, _g, km) => 100 + Math.floor((km + 4) / 5))};
    case 'coast':
      if (port !== 'cobalt') return null;
      return {generation: 9, port, rows: [['isle', 470, 0, 100], ['isle', 471, 0, 160]]};
    case 'audit':
      // Второй источник: ручная контрольная ведомость, не вызов расчётчика.
      if (port !== 'cobalt') return null;
      return {generation: 9, port, rows: [
        ['main', 640, 0, 100], ['main', 641, 0, 160],
        ['isle', 470, 0, 100], ['isle', 471, 0, 160],
        ['main', 1, 1, 101], ['main', 1, 5, 101], ['main', 1, 6, 102],
      ]};
    default:
      throw new Error('unknown meter');
  }
}

console.log(JSON.stringify(read()));
