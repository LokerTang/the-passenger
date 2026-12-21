/** 车种标签分组：2026 版车次编排（X/G/T/K/D/C，不含 S）与界面合并标签的纯逻辑。 */
import assert from 'node:assert/strict'
import {
  DEFAULT_TRAIN_TYPES,
  TYPE_OPTIONS,
  isTypeActive,
  toggleTypeSelection,
} from '../src/trainTypes'

assert.deepEqual(DEFAULT_TRAIN_TYPES, ['X', 'G', 'T', 'K', 'D', 'C'])
assert.deepEqual(
  TYPE_OPTIONS.map((o) => [o.key, o.label, o.types]),
  [
    ['GTK', 'G/T/K 高速', ['X', 'G', 'T', 'K']],
    ['D', 'D 动集', ['D']],
    ['C', 'C 城际', ['C']],
  ],
)
assert.deepEqual(TYPE_OPTIONS.flatMap((o) => o.types), DEFAULT_TRAIN_TYPES)
assert.equal(TYPE_OPTIONS.some((o) => o.types.includes('S')), false, 'S 市郊不纳入')
assert.equal(isTypeActive(DEFAULT_TRAIN_TYPES, 'GTK'), true)

const withGtk = ['X', 'G', 'T', 'K']
const offGtk = toggleTypeSelection(DEFAULT_TRAIN_TYPES, TYPE_OPTIONS[0])
assert.deepEqual(offGtk, ['D', 'C'], '关闭高速组同时移除 X/G/T/K')
assert.deepEqual(toggleTypeSelection(offGtk, TYPE_OPTIONS[0]), DEFAULT_TRAIN_TYPES)
assert.deepEqual(toggleTypeSelection(DEFAULT_TRAIN_TYPES, TYPE_OPTIONS[1]), ['X', 'G', 'T', 'K', 'C'])
assert.deepEqual(
  toggleTypeSelection(withGtk, TYPE_OPTIONS[0]),
  withGtk,
  '只剩一组时不能全关（至少保留一个车种）',
)
console.log('train-types ok')
