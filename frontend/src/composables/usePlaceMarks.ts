/** 收藏 / 去过：localStorage 本地偏好，桌面与移动端通用。 */
import { ref } from 'vue'
import { loadKeys, placeKey, saveKeys } from '../storage'

type Place = { province: string; city: string; county: string }

export function usePlaceMarks() {
  const favorites = ref<string[]>(loadKeys('favorites'))
  const visited = ref<string[]>(loadKeys('visited'))
  const hideVisited = ref(false)

  function isFav(c: Place): boolean {
    return favorites.value.includes(placeKey(c))
  }
  function isVisited(c: Place): boolean {
    return visited.value.includes(placeKey(c))
  }
  function toggleIn(list: string[], key: string): string[] {
    return list.includes(key) ? list.filter((x) => x !== key) : [...list, key]
  }
  function toggleFav(c: Place): void {
    favorites.value = toggleIn(favorites.value, placeKey(c))
    saveKeys('favorites', favorites.value)
  }
  function toggleVisited(c: Place): void {
    visited.value = toggleIn(visited.value, placeKey(c))
    saveKeys('visited', visited.value)
  }

  return { favorites, visited, hideVisited, isFav, isVisited, toggleFav, toggleVisited }
}
