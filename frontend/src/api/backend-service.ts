import { request } from './client'
import { moduleMeta } from '@/data/modules'
import { projectionFor } from '@/domain/projection'
import type {
  ActionResult,
  DetailResult,
  EntryRow,
  OverviewResult,
  PageResult,
} from '@/data/types'

export { moduleMeta }

/** 导出文件返回的版本信息：用同一 token 取详情，详情与文件必定是同一轮。 */
export type ExportHandle = {
  token: string
  version: string
}

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  const payload = (await response.json()) as PageResult
  // 列表读取的版本号：之后打开详情时用它判断这期间有没有被别的标签页改过。
  payload.version = response.headers.get('X-Resource-Version') ?? ''
  return payload
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  // 只提交公开字段：保留字段由后端按资源契约处理，前端不越界代填。
  const meta = moduleMeta(key)
  const payload = Object.fromEntries(
    projectionFor(meta).publicFields
      .filter((field) => field in values)
      .map((field) => [field, values[field]]),
  )
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values: payload }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

/**
 * 维度发布确认采用：只提交发布自身的公开字段和要采纳的快照编号，
 * 快照日期/引用批次由后端从快照冻结结果里读，前端不拼装。
 * `expectedSnapshotVersion` 是打开快照详情时记下的版本；已经变化时后端会请重新获取。
 */
export async function adoptSnapshot(
  values: Record<string, string>,
  snapshotId: string,
  expectedSnapshotVersion: string,
): Promise<ActionResult> {
  const meta = moduleMeta('dim_publish')
  const payload = Object.fromEntries(
    projectionFor(meta).publicFields
      .filter((field) => field in values)
      .map((field) => [field, values[field]]),
  )
  const response = await request('/api/dim_publish/adopt', {
    method: 'POST',
    body: JSON.stringify({
      values: payload,
      snapshot_id: snapshotId,
      expected_snapshot_version: expectedSnapshotVersion || null,
    }),
  })
  return await response.json()
}

/**
 * 读取详情。传入 `projectionToken` 时拿到的是那一轮导出冻结的详情；
 * 版本对不上时后端返回 409，这里转成可读提示，让用户重新获取。
 */
export async function fetchEntry(
  key: string,
  id: number,
  options: { projectionToken?: string; expectedVersion?: string } = {},
): Promise<DetailResult> {
  const params = new URLSearchParams()
  if (options.projectionToken) params.set('projection', options.projectionToken)
  const query = params.toString()
  const response = await request(`/api/${key}/${id}${query ? `?${query}` : ''}`)
  if (response.status === 409) {
    throw new Error('详情与文件已不是同一轮，请重新获取')
  }
  if (!response.ok) throw new Error('业务详情读取失败')
  const entry = (await response.json()) as EntryRow
  const version = response.headers.get('X-Resource-Version') ?? ''
  if (options.expectedVersion && version && version !== options.expectedVersion) {
    throw new Error('详情已更新，请重新获取')
  }
  return { entry, version }
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<ExportHandle> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
  return {
    token: response.headers.get('X-Projection-Token') ?? '',
    version: response.headers.get('X-Resource-Version') ?? '',
  }
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
