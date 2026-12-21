/**
 * 车种标签与 2026 版《列车车次编排规定》（第二批 2026-12-28 生效）对齐：
 *   X（>350 km/h，预留）/ G（350）/ T（300）/ K（200–250）合并为一个「G/T/K 高速」标签；
 *   D = 动力集中动车组；C = 城际动车组；S（市郊通勤）明确不纳入，以后也不加。
 *
 * 后端只认单个字母，这里负责把界面分组展开成实际传给接口的车种列表。
 */
export interface TypeOption {
  key: string
  label: string
  types: string[]
}

/** 顺序与后端一致：速度从高到低 */
export const DEFAULT_TRAIN_TYPES = ['X', 'G', 'T', 'K', 'D', 'C']

export const TYPE_OPTIONS: TypeOption[] = [
  { key: 'GTK', label: 'G/T/K 高速', types: ['X', 'G', 'T', 'K'] },
  { key: 'D', label: 'D 动集', types: ['D'] },
  { key: 'C', label: 'C 城际', types: ['C'] },
]

export function isTypeActive(selected: string[], key: string): boolean {
  const opt = TYPE_OPTIONS.find((o) => o.key === key)
  if (!opt) return selected.includes(key)
  return opt.types.every((t) => selected.includes(t))
}

/** 点击标签：整组开/关；至少保留一个车种（与原 G/D/C 单选逻辑一致） */
export function toggleTypeSelection(selected: string[], option: TypeOption): string[] {
  const on = isTypeActive(selected, option.key)
  const rest = selected.filter((t) => !option.types.includes(t))
  const next = on ? rest : [...rest, ...option.types]
  if (!next.length) return [...selected]
  // 始终按默认口径排序，避免界面上看不出顺序、也便于缓存键一致
  return DEFAULT_TRAIN_TYPES.filter((t) => next.includes(t))
}
