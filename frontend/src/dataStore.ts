/**
 * 数据覆盖层（IndexedDB）。
 *
 * APK 里的 assets/public/static-data 是只读的，改不了。所以「更新数据」的做法是
 * 在它上面盖一层：用户在应用内拉下来的新数据存在 IndexedDB，读取时优先用它，
 * 没有再回落到内置 assets。
 *
 * 只存原始 JSON 文本（不存对象）：IndexedDB 结构化克隆一个 3MB 的对象比存字符串慢，
 * 而且按城市分键之后，单次查询只 parse 当前那一城的 ~180KB，首屏不受总量影响。
 */

const DB_NAME = 'the-passenger-data'
const DB_VERSION = 1
const STORE = 'kv'

/** 键名约定：index / manifest / local_state / city:<城市名> */
export const KEY_INDEX = 'index'
export const KEY_MANIFEST = 'remote_manifest'
export const KEY_STATE = 'local_state'
export const cityKey = (name: string) => `city:${name}`

let dbPromise: Promise<IDBDatabase | null> | null = null

function hasIDB(): boolean {
  try {
    return typeof indexedDB !== 'undefined' && indexedDB !== null
  } catch {
    return false
  }
}

function openDB(): Promise<IDBDatabase | null> {
  if (!hasIDB()) return Promise.resolve(null)
  if (dbPromise) return dbPromise
  dbPromise = new Promise((resolve) => {
    let req: IDBOpenDBRequest
    try {
      req = indexedDB.open(DB_NAME, DB_VERSION)
    } catch {
      resolve(null)
      return
    }
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE)
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => resolve(null)
    // 被其它标签页/旧版本阻塞时也别卡死，直接降级到内置数据
    req.onblocked = () => resolve(null)
  })
  return dbPromise
}

export async function kvGet(key: string): Promise<string | null> {
  const db = await openDB()
  if (!db) return null
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE, 'readonly')
      const req = tx.objectStore(STORE).get(key)
      req.onsuccess = () => resolve(typeof req.result === 'string' ? req.result : null)
      req.onerror = () => resolve(null)
    } catch {
      resolve(null)
    }
  })
}

/**
 * 一次性写入一批键值。
 *
 * 必须放在**同一个事务**里：更新 29 个城市时如果逐个写，中途失败或用户杀进程会
 * 留下「一半新一半旧」的数据，查出来的结果互相矛盾。单事务要么全成、要么全不成。
 */
export async function kvSetMany(entries: Record<string, string>): Promise<boolean> {
  const db = await openDB()
  if (!db) return false
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE, 'readwrite')
      const store = tx.objectStore(STORE)
      for (const [k, v] of Object.entries(entries)) store.put(v, k)
      tx.oncomplete = () => resolve(true)
      tx.onerror = () => resolve(false)
      tx.onabort = () => resolve(false)
    } catch {
      resolve(false)
    }
  })
}

/** 清空覆盖层，回到内置数据 */
export async function kvClear(): Promise<boolean> {
  const db = await openDB()
  if (!db) return false
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE, 'readwrite')
      tx.objectStore(STORE).clear()
      tx.oncomplete = () => resolve(true)
      tx.onerror = () => resolve(false)
      tx.onabort = () => resolve(false)
    } catch {
      resolve(false)
    }
  })
}

/** 已占用的键（用于判断是否装过更新数据） */
export async function kvKeys(): Promise<string[]> {
  const db = await openDB()
  if (!db) return []
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE, 'readonly')
      const req = tx.objectStore(STORE).getAllKeys()
      req.onsuccess = () => resolve((req.result || []).map(String))
      req.onerror = () => resolve([])
    } catch {
      resolve([])
    }
  })
}
