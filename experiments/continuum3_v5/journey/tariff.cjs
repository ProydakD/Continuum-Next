'use strict';

const tariff = {"mainMax":500,"isleMax":500,"kmUnit":5};

module.exports = (zone, grams, km) => {
  const max = zone === 'isle' ? tariff.isleMax : tariff.mainMax;
  return (grams <= max ? 100 : 160) + Math.ceil(km / tariff.kmUnit);
};
