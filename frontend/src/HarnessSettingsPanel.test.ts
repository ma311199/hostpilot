import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import HarnessSettingsPanel from './HarnessSettingsPanel.vue'

const defaults = {
  max_context_messages: 40,
  max_memory_context_chars: 16000,
  max_request_chars: 32000,
  max_response_chars: 100000,
  request_token_budget: 20000,
  request_tool_call_budget: 5,
  request_retrieval_call_budget: 2,
  request_timeout_seconds: 60,
  plan_max_tasks: 10,
  plan_tool_agent_max_turns: 5,
  plan_tool_candidate_limit: 5,
  plan_result_history_limit: 32,
  plan_result_history_max_chars: 65536,
  routing_minimum_business_confidence: 0.85,
  routing_minimum_business_margin: 0.3,
  routing_minimum_plan_candidate_confidence: 0.5,
  routing_max_plan_candidates: 5,
  routing_max_business_candidates: 32,
}

describe('Harness runtime settings', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('loads current limits and saves the complete runtime configuration', async () => {
    const saved = {
      ...defaults,
      request_token_budget: 12000,
      request_tool_call_budget: 3,
      plan_result_history_limit: 16,
      plan_result_history_max_chars: 24000,
    }
    const fetchMock = vi.fn().mockImplementation((_: string, init?: RequestInit) => (
      Promise.resolve(new Response(
        JSON.stringify(init?.method === 'PUT' ? saved : defaults),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ))
    ))
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mount(HarnessSettingsPanel)
    await flushPromises()

    expect(wrapper.text()).toContain('上下文与消息限制')
    expect(wrapper.findAll('details.harness-settings-group')).toHaveLength(5)
    expect(wrapper.find('details.harness-settings-group[open]').text()).toContain('上下文与消息限制')
    await wrapper.findAll('summary.harness-settings-group-heading')[1].trigger('click')
    expect(wrapper.text()).toContain('历史成功结果仅供 Planner 参考')
    await wrapper.get('input[aria-label="Plan 历史成功结果条数"]').setValue('16')
    await wrapper.get('input[aria-label="Plan 历史结果总字符数"]').setValue('24000')
    await wrapper.findAll('summary.harness-settings-group-heading')[3].trigger('click')
    await wrapper.get('input[aria-label="Token 预算"]').setValue('12000')
    await wrapper.get('input[aria-label="工具调用次数"]').setValue('3')
    await wrapper.get('input[aria-label="每个子任务最多 ReAct 轮数"]').setValue('5')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    const saveCall = fetchMock.mock.calls.find((call) => call[1]?.method === 'PUT')
    expect(saveCall).toBeDefined()
    expect(JSON.parse(saveCall?.[1]?.body as string)).toMatchObject({
      request_token_budget: 12000,
      request_tool_call_budget: 3,
      max_context_messages: 40,
      plan_tool_agent_max_turns: 5,
      plan_result_history_limit: 16,
      plan_result_history_max_chars: 24000,
    })
    expect(wrapper.get('[role="status"]').text()).toContain('立即应用')
    wrapper.unmount()
  })

  it('shows a safe error when configuration cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('private backend detail')))

    const wrapper = mount(HarnessSettingsPanel)
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('无法连接后端')
    expect(wrapper.text()).not.toContain('private backend detail')
    wrapper.unmount()
  })
})


it('shows fixed unavailable profiles without speculative editable limits', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
    ...defaults,
    stdio_mcp_profiles: { 'web-screenshot-search': null, 'web-screenshot-capture': null },
    stdio_mcp_profile_controls: {
      'web-screenshot-search': { available: false, reason: '缺少已验证的资源边界。', bounds: {} },
      'web-screenshot-capture': { available: false, reason: '缺少已验证的资源边界。', bounds: {} },
    },
  }), { status: 200 })))
  const wrapper = mount(HarnessSettingsPanel)
  await flushPromises()
  expect(wrapper.text()).toContain('web-screenshot-search')
  expect(wrapper.text()).toContain('web-screenshot-capture')
  expect(wrapper.text()).toContain('缺少已验证的资源边界')
  expect(wrapper.findAll('input[data-stdio-profile]')).toHaveLength(0)
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('edits only measured controls, validates bounds and uses saved response values', async () => {
  const profile = {
    cpu_quota_percent: 10, memory_limit_bytes: 1024, process_limit: 2,
    startup_timeout_seconds: 1, tool_timeout_seconds: 2, max_concurrent_calls: 1, pool_size: 1,
  }
  const body = { ...defaults,
    stdio_mcp_profiles: { 'web-screenshot-search': profile, 'web-screenshot-capture': null },
    stdio_mcp_profile_controls: {
      'web-screenshot-search': { available: true, reason: null, bounds: {
        cpu_quota_percent: { minimum: 10, maximum: 20, integer: true },
      } },
      'web-screenshot-capture': { available: false, reason: '未验证', bounds: {} },
    },
  }
  const fetchMock = vi.fn().mockImplementation((_: string, init?: RequestInit) => Promise.resolve(
    new Response(JSON.stringify(init?.method === 'PUT' ? {
      ...body, stdio_mcp_profiles: { ...body.stdio_mcp_profiles,
        'web-screenshot-search': { ...profile, cpu_quota_percent: 15 } },
    } : body), { status: 200 }),
  ))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(HarnessSettingsPanel)
  await flushPromises()
  const input = wrapper.get('input[data-stdio-profile="web-screenshot-search"]')
  expect(input.attributes('min')).toBe('10')
  expect(input.attributes('max')).toBe('20')
  await input.setValue('21')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.get('[role="alert"]').text()).toContain('资源')
  expect(fetchMock.mock.calls).toHaveLength(1)
  await input.setValue('20')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect((input.element as HTMLInputElement).value).toBe('15')
  const sent = JSON.parse(fetchMock.mock.calls[1]?.[1]?.body as string)
  expect(sent.stdio_mcp_profiles['web-screenshot-search'].cpu_quota_percent).toBe(20)
  expect(sent.stdio_mcp_profile_controls).toBeUndefined()
  wrapper.unmount()
  vi.unstubAllGlobals()
})


it('allows unrelated saves when a legacy measured resource record is null', async () => {
  const resourceDefaults = {
    cpu_quota_percent: 10, memory_limit_bytes: 1024, process_limit: 2,
    startup_timeout_seconds: 1, tool_timeout_seconds: 2, max_concurrent_calls: 1, pool_size: 1,
  }
  const body = { ...defaults,
    stdio_mcp_profiles: { 'web-screenshot-search': null, 'web-screenshot-capture': null },
    stdio_mcp_profile_controls: {
      'web-screenshot-search': { available: false, reason: '资源未设置', bounds: {
        cpu_quota_percent: { minimum: 10, maximum: 20, integer: true },
      } },
      'web-screenshot-capture': { available: false, reason: '未验证', bounds: {} },
    },
  }
  const fetchMock = vi.fn().mockImplementation((_: string, init?: RequestInit) => Promise.resolve(
    new Response(JSON.stringify(init?.method === 'PUT' ? {
      ...body, request_token_budget: 1234,
      stdio_mcp_profiles: { ...body.stdio_mcp_profiles, 'web-screenshot-search': resourceDefaults },
    } : body), { status: 200 }),
  ))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(HarnessSettingsPanel)
  await flushPromises()
  expect(wrapper.findAll('input[data-stdio-profile]')).toHaveLength(0)
  await wrapper.get('input[aria-label="Token 预算"]').setValue('1234')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  const sent = JSON.parse(fetchMock.mock.calls[1]?.[1]?.body as string)
  expect(sent.request_token_budget).toBe(1234)
  expect(sent.stdio_mcp_profiles['web-screenshot-search']).toBeNull()
  expect((wrapper.get('input[data-stdio-profile="web-screenshot-search"]').element as HTMLInputElement)
    .value).toBe('10')
  wrapper.unmount()
  vi.unstubAllGlobals()
})
