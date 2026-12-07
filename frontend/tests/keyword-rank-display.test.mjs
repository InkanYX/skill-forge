import test from 'node:test';
import assert from 'node:assert/strict';
import { rankPosition, rankTime } from '../src/keywordRankDisplay.ts';

test('natural rank conversion observes page boundaries and configurable page size', () => {
  assert.equal(rankPosition(19), 'P1-19');
  assert.equal(rankPosition(48), 'P1-48');
  assert.equal(rankPosition(49), 'P2-1');
  assert.equal(rankPosition(97), 'P3-1');
  assert.equal(rankPosition(49, 24), 'P3-1');
  for (const value of [null, undefined, 0, -1, NaN, Infinity, 1.5]) assert.equal(rankPosition(value), '—');
});

test('times distinguish missing and timezone-free source values, normalize explicit offsets', () => {
  assert.equal(rankTime(null), '未提供');
  assert.equal(rankTime('2026-12-02 09:00:00'), '2026-12-02 09:00:00（来源未注明时区）');
  assert.match(rankTime('2026-12-02T01:00:00Z'), /2026.*12.*2.*09:00:00.*北京时间/);
  assert.equal(rankTime(1796173200), rankTime(1796173200000));
  assert.equal(rankTime('1796173200'), rankTime(1796173200000));
  assert.equal(rankTime('badZ'), '时间格式无法识别');
});
