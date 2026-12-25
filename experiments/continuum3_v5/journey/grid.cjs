'use strict';

const fee = require(process.argv[2]);
const observations = [];
for (const zone of ['main', 'isle']) {
  for (const grams of [1, 469, 470, 471, 499, 500, 501, 639, 640, 641, 999]) {
    for (const km of [0, 1, 4, 5, 6, 9, 10, 11, 51]) {
      observations.push([zone, grams, km, fee(zone, grams, km)]);
    }
  }
}
console.log(JSON.stringify(observations));
