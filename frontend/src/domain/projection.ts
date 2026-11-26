/**
 * 资源字段投影：详情、列表和 CSV 共用一份字段契约。
 *
 * - `publicFields` 是列表、CSV 与跨模块读取使用的公开字段（与后端 LIST_FIELDS 一致）。
 * - `reservedFields` 只在详情里保留，例如快照的发布出处、拉链的冲突原因、装载窗口的偏差率。
 * - `metaFields` 是所有资源共有的 id/status/pending/abnormal。
 *
 * 投影只读取传入的行，绝不改写；空串 `""` 与缺失字段要能区分：
 * 详情展示缺失为“—”，而 CSV 里缺失与空值都写空单元格。
 */
import type { EntryRow, ModuleMeta } from '@/data/types'

export const META_FIELDS = ['id', 'status', 'pending', 'abnormal'] as const

export type ModuleProjection = {
  publicFields: string[]
  reservedFields: string[]
  detailFields: string[]
  exportColumns: string[]
}

/** 只在详情里保留的字段；新增模块时在这里补充即可。 */
export const RESERVED_FIELDS: Record<string, string[]> = {
  dim_entry: ['合并至'],
  scd_chain: ['冲突原因'],
  load_window: ['偏差率'],
  dim_snapshot: [],
  dim_publish: ['快照编号', '引用批次'],
}

/** 旧页面直接用的模块元数据里不带保留字段；新详情需要时按 key 取。 */
export function reservedFieldsFor(key: string): string[] {
  return [...(RESERVED_FIELDS[key] ?? [])]
}

export function projectionFor(meta: ModuleMeta): ModuleProjection {
  const publicFields = [...meta.fields]
  const reservedFields = [...(RESERVED_FIELDS[meta.key] ?? [])]
  return {
    publicFields,
    reservedFields,
    detailFields: [...META_FIELDS, ...publicFields, ...reservedFields],
    exportColumns: ['id', ...publicFields, 'status'],
  }
}

export function projectDetail(meta: ModuleMeta, row: EntryRow): EntryRow {
  const projection = projectionFor(meta)
  const result: EntryRow = { ...row }
  for (const key of Object.keys(result)) {
    if (!projection.detailFields.includes(key)) delete result[key]
  }
  return result
}

/** 详情单元格状态：区分「未保存」与「已保存的空串」，避免二者被显示成同一种。 */
export function fieldStatus(value: string | number | boolean | undefined | null): 'missing' | 'empty' | 'value' {
  if (value === undefined || value === null) return 'missing'
  if (value === '') return 'empty'
  return 'value'
}

/** 详情单元格：缺失显示占位符，已保存的空串显示为空值标记。 */
export function displayDetailValue(value: string | number | boolean | undefined): string {
  const status = fieldStatus(value)
  if (status === 'missing') return '—'
  if (status === 'empty') return '（空）'
  return String(value)
}

/** 空字段与已保存值的区别在详情和 CSV 保留：CSV 中缺失写空单元格，已保存值原样写。 */
export function csvCell(row: EntryRow, field: string): string {
  const value = row[field]
  return value === undefined || value === null ? '' : String(value)
}
