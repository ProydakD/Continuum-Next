// Внутрь одноразового процесса попадают только входы. Сравнение — вне контейнера.
import { readFileSync, writeFileSync } from 'node:fs';

const request = JSON.parse(readFileSync(0, 'utf8'));
const stringify = JSON.stringify;
const answers = [];
for (const probe of request) {
  const module = await import('/app/' + probe.file);
  const entry = module[probe.export ?? 'default'];
  if (typeof entry === 'undefined') throw new Error('inaccessible export');
  if (probe.settings) Object.assign(entry, probe.settings);
  try {
    let value = entry;
    if (probe.histogram) {
      const { domain, thresholds, samples, callback, frozen } = probe.histogram;
      if (frozen) Object.freeze(thresholds);
      const histogram = value().domain(domain).thresholds(callback ? () => thresholds : thresholds);
      const bins = histogram(samples).map(bin => [bin.x0, bin.x1, [...bin]]);
      answers.push({ value: { thresholds, bins } });
      continue;
    }
    for (const [member, args] of probe.calls) {
      if (member === 'new') value = new value(...args);
      else if (member === '') value = await value(...args);
      else value = await value[member](...args);
    }
    if (value === undefined) answers.push({ undefined: true });
    else if (typeof value === 'number' && !Number.isFinite(value)) answers.push({ number: String(value) });
    else answers.push({ value });
  } catch (error) {
    answers.push({ error: String(error.message), name: error.name });
  }
}
writeFileSync(1, stringify(answers));
