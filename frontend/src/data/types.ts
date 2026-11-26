/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
  /** 读取时点的模块版本号（来自响应头），用于打开详情时校验有没有被别的标签页改过。 */
  version?: string
}

export type ActionResult = {
  ok: boolean
  message: string
}

/** 详情读取结果：`version` 是读取时点的模块版本，用于和导出文件对齐。 */
export type DetailResult = {
  entry: EntryRow
  version: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
