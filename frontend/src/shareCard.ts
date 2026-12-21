/**
 * 一键分享图：把地图快照与统计合成 1080 宽 PNG。
 *
 * 之前这段 canvas 绘制逻辑（约 90 行）长在 App.vue 里，和查询状态混在一起；
 * 抽成模块后 App 只负责调用与提示。
 */
import { saveShareImage } from './api'

export interface ShareImage {
  dataUrl: string
  filename: string
}

export async function composeShareImage(result: any, mapUrl: string | null): Promise<ShareImage | null> {
  if (!result) return null
  const q = result.query
  const s = result.stats

  const W = 1080
  const headerH = 180
  const mapH = 840
  const statsH = 160
  const footerH = 90
  const H = headerH + mapH + statsH + footerH

  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const ctx = canvas.getContext('2d')
  if (!ctx) return null

  ctx.fillStyle = '#f7f3ec'
  ctx.fillRect(0, 0, W, H)

  ctx.textAlign = 'center'
  ctx.textBaseline = 'alphabetic'
  ctx.fillStyle = '#221f1b'
  ctx.font = 'bold 62px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillText(`${q.origin} · ${Math.round(q.max_minutes / 60)} 小时高铁圈`, W / 2, 92)
  ctx.font = '28px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillStyle = '#867e73'
  ctx.fillText(`共 ${s.county_count ?? 0} 个县市可直达 · ${q.date} 时刻表`, W / 2, 142)

  if (mapUrl) {
    try {
      const img = await new Promise<HTMLImageElement>((resolve, reject) => {
        const im = new Image()
        im.onload = () => resolve(im)
        im.onerror = reject
        im.src = mapUrl
      })
      const scale = Math.min(mapH / img.height, (W - 40) / img.width)
      const dw = img.width * scale
      const dh = img.height * scale
      ctx.drawImage(img, (W - dw) / 2, headerH + (mapH - dh) / 2, dw, dh)
    } catch {
      /* 地图导出失败就只出文字卡片 */
    }
  }

  const sy = headerH + mapH
  const stats: [string, string][] = [
    [String(s.county_count ?? 0), '可达县市'],
    [String(s.station_count ?? 0), '直达车站'],
    [String(s.city_count ?? 0), '覆盖城市'],
  ]
  stats.forEach(([v, label], i) => {
    const x = W * (0.22 + i * 0.28)
    ctx.fillStyle = '#221f1b'
    ctx.font = 'bold 54px "PingFang SC","Microsoft YaHei",sans-serif'
    ctx.fillText(v, x, sy + 72)
    ctx.fillStyle = '#867e73'
    ctx.font = '24px "PingFang SC","Microsoft YaHei",sans-serif'
    ctx.fillText(label, x, sy + 118)
  })

  ctx.fillStyle = '#867e73'
  ctx.font = '22px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillText('高铁旅人 · The Passenger', W / 2, H - 46)
  ctx.font = '18px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillText('数据来自 12306 公开查询，仅供出行参考', W / 2, H - 16)

  return {
    dataUrl: canvas.toDataURL('image/png'),
    filename: `高铁旅人-${q.origin}-${Math.round(q.max_minutes / 60)}小时.png`,
  }
}

/**
 * 生成并保存分享图。优先走后端保存（桌面端返回路径），失败退回浏览器下载。
 * 返回用于界面提示的结果。
 */
export async function exportShareImage(
  result: any,
  mapUrl: string | null,
): Promise<{ ok: boolean; path?: string; message: string }> {
  const img = await composeShareImage(result, mapUrl)
  if (!img) return { ok: false, message: '分享图生成失败' }
  try {
    const saved = await saveShareImage(img.dataUrl, img.filename)
    return { ok: true, path: saved.path, message: `分享图已保存到 ${saved.path}` }
  } catch {
    // 后端保存失败（例如纯浏览器调试），退回 <a download>
    const a = document.createElement('a')
    a.download = img.filename
    a.href = img.dataUrl
    a.click()
    return { ok: true, message: '分享图已生成，请查看浏览器下载目录' }
  }
}
