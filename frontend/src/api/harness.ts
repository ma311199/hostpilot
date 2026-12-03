export const stdioProfileIds = ['web-screenshot-search', 'web-screenshot-capture'] as const
export type StdioProfileId = typeof stdioProfileIds[number]
export interface StdioProfileResources {
  cpu_quota_percent: number
  memory_limit_bytes: number
  process_limit: number
  startup_timeout_seconds: number
  tool_timeout_seconds: number
  max_concurrent_calls: number
  pool_size: number
}
export type StdioResourceField = keyof StdioProfileResources
export interface StdioProfileControls {
  available: boolean
  reason: string | null
  bounds: Partial<Record<StdioResourceField, { minimum: number; maximum: number; integer: boolean }>>
}
export interface HarnessConfigurationResponse extends HarnessConfiguration {
  stdio_mcp_profile_controls: Record<StdioProfileId, StdioProfileControls>
}

export interface HarnessConfiguration {
  stdio_mcp_profiles: Record<StdioProfileId, StdioProfileResources | null>
  max_context_messages: number
  max_memory_context_chars: number
  max_request_chars: number
  max_response_chars: number
  request_token_budget: number
  request_tool_call_budget: number
  request_retrieval_call_budget: number
  request_timeout_seconds: number
  plan_max_tasks: number
  plan_tool_agent_max_turns: number
  plan_tool_candidate_limit: number
  plan_result_history_limit: number
  plan_result_history_max_chars: number
  routing_minimum_business_confidence: number
  routing_minimum_business_margin: number
  routing_minimum_plan_candidate_confidence: number
  routing_max_plan_candidates: number
  routing_max_business_candidates: number
}

const defaultApiBaseUrl = 'http://127.0.0.1:8000/api/v1'

function getApiBaseUrl(): string {
  const configuredUrl = import.meta.env.VITE_HOSTPILOT_API_BASE_URL as string | undefined
  return (configuredUrl?.trim() || defaultApiBaseUrl).replace(/\/$/, '')
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    })
  } catch {
    throw new Error('无法连接后端，请确认 FastAPI 服务已启动。')
  }

  if (!response.ok) {
    let detail = `Harness 配置请求失败（HTTP ${response.status}）。`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // Keep the status based error when the server did not return JSON.
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

export function getHarnessConfiguration(): Promise<HarnessConfigurationResponse> {
  return request<HarnessConfigurationResponse>('/harness/configuration')
}

export function saveHarnessConfiguration(
  configuration: HarnessConfiguration,
): Promise<HarnessConfigurationResponse> {
  return request<HarnessConfigurationResponse>('/harness/configuration', {
    method: 'PUT',
    body: JSON.stringify(configuration),
  })
}
