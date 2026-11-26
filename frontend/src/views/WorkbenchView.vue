<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-if="isPublish"
          class="btn"
          data-testid="open-adopt"
          type="button"
          @click="openAdopt"
        >
          从快照确认采用
        </button>
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`detail-${row.id}`"
              @click="openDetail(row)"
            >
              详情
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showAdopt" class="modal-backdrop" data-testid="adopt-modal">
      <form class="modal" @submit.prevent="submitAdopt">
        <h3>从快照确认采用</h3>
        <label class="create-field">
          <span>快照编号</span>
          <input v-model="adoptSnapshotId" data-testid="adopt-snapshot-id" required @change="loadAdoptSnapshot" />
        </label>
        <label v-for="field in adoptFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="adoptValues[field]" :data-testid="`adopt-${field}`" :required="requiredFields.includes(field)" />
        </label>
        <p v-if="adoptSnapshot" class="page-desc" data-testid="adopt-preview">
          将采用快照 {{ adoptSnapshot.快照编号 }}：日期 {{ adoptSnapshot.快照日期 }}，
          引用批次 {{ adoptSnapshot.引用批次 ?? '—' }}
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showAdopt = false">取消</button>
          <button class="btn primary" data-testid="submit-adopt" type="submit" :disabled="creating || !adoptSnapshot">
            {{ creating ? '提交中…' : '确认采用' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="detailRow" class="modal-backdrop" data-testid="detail-modal">
      <div class="modal">
        <h3>{{ meta.entity }}详情</h3>
        <table class="data-table" data-testid="detail-fields">
          <tbody>
            <tr v-for="field in detailFields" :key="field">
              <th>{{ field }}</th>
              <td :data-testid="`detail-field-${field}`">
                {{ displayDetailValue(detailRow[field]) }}
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="detailVersion" class="page-desc">读取版本：{{ detailVersion }}</p>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="close-detail" @click="closeDetail">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  adoptSnapshot as submitSnapshotAdoption,
  createEntry,
  downloadEntries,
  fetchEntry,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import { displayDetailValue, projectDetail, projectionFor } from '@/domain/projection'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const projection = projectionFor(meta)
const isPublish = meta.key === 'dim_publish'
const requiredFields = ['发布编号', '所属维度', '发布版本']
const adoptFields = computed(() =>
  projection.publicFields.filter((field) => field !== '快照日期' && field !== '下游引用数' && field !== '发布时间'),
)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
// 列表读取时点记下的版本号；打开详情时用它发现「列表已旧」。
const listVersion = ref('')
const lastExport = ref<{ token: string; version: string } | null>(null)
const detailRow = ref<EntryRow | null>(null)
const detailVersion = ref('')
const detailFields = computed(() => projection.detailFields.filter((field) => field !== 'id'))
const showAdopt = ref(false)
const adoptSnapshotId = ref('')
const adoptVersion = ref('')
const adoptSnapshot = ref<EntryRow | null>(null)
const adoptValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    lastExport.value = await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function openAdopt() {
  errorMessage.value = ''
  adoptSnapshotId.value = ''
  adoptVersion.value = ''
  adoptSnapshot.value = null
  adoptValues.value = Object.fromEntries(
    adoptFields.value.map((field) => [field, '']),
  )
  showAdopt.value = true
}

// 按快照编号读取那一笔快照的公开详情，记下版本号，确认采用时一并回传校验。
async function loadAdoptSnapshot() {
  errorMessage.value = ''
  adoptSnapshot.value = null
  adoptVersion.value = ''
  const snapshotId = adoptSnapshotId.value.trim()
  if (!snapshotId) return
  try {
    const list = await listEntries('dim_snapshot', { 快照编号: snapshotId })
    const match = list.items.find((item) => item.快照编号 === snapshotId)
    if (!match) throw new Error(`快照 ${snapshotId} 不存在或已归档`)
    const detail = await fetchEntry('dim_snapshot', Number(match.id))
    adoptSnapshot.value = detail.entry
    adoptVersion.value = detail.version
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '快照详情读取失败'
  }
}

async function submitAdopt() {
  if (!adoptSnapshot.value) return
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await submitSnapshotAdoption(
      adoptValues.value,
      adoptSnapshotId.value.trim(),
      adoptVersion.value,
    )
    if (!result.ok) throw new Error(result.message)
    showAdopt.value = false
    await reload()
  } catch (error) {
    // 快照已在别的标签页更新：版本对不上，请用户重新获取后再确认采用。
    errorMessage.value = error instanceof Error ? error.message : '确认采用失败'
  } finally {
    creating.value = false
  }
}

async function openDetail(row: EntryRow) {
  errorMessage.value = ''
  const exported = lastExport.value
  const listedVersion = listVersion.value
  try {
    if (exported?.token) {
      // 有导出时以那一轮投影为准：拿到的详情与刚下载的文件逐字段一致。
      const result = await fetchEntry(meta.key, Number(row.id), {
        projectionToken: exported.token,
      })
      detailRow.value = projectDetail(meta, result.entry)
      detailVersion.value = result.version
      return
    }
    const result = await fetchEntry(meta.key, Number(row.id))
    detailRow.value = projectDetail(meta, result.entry)
    detailVersion.value = result.version
    if (listedVersion && result.version && listedVersion !== result.version) {
      // 列表与详情之间被另一标签页改过：按实际读取时的版本请用户重取，不拼旧值。
      errorMessage.value = '列表已在别处更新，详情已按最新版本读取，请重新查询确认'
    }
  } catch (error) {
    lastExport.value = null
    errorMessage.value = error instanceof Error ? error.message : '详情读取失败'
  }
}

function closeDetail() {
  detailRow.value = null
  detailVersion.value = ''
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    listVersion.value = payload.version ?? ''
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
