"use client"

import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"

import { PageContainer, PageHeader } from "@/components/page-header"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Select } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { api } from "@/lib/api"
import type { UsageSeriesPoint } from "@/lib/types"

const CHART_COLORS = [
  "oklch(0.74 0.17 350)",
  "oklch(0.72 0.14 200)",
  "oklch(0.78 0.15 140)",
  "oklch(0.80 0.15 80)",
  "oklch(0.66 0.18 290)",
  "oklch(0.70 0.16 30)",
]

function StatCard({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-5">
        <div className="text-xs font-semibold text-muted-foreground">{label}</div>
        <div className="mt-1 text-2xl font-extrabold tracking-tight">{value}</div>
        {hint && <div className="mt-0.5 text-xs text-muted-foreground">{hint}</div>}
      </CardContent>
    </Card>
  )
}

function aggregateByDate(series: UsageSeriesPoint[]) {
  const map = new Map<string, { date: string; input: number; output: number; total: number }>()
  for (const p of series) {
    const e = map.get(p.date) ?? { date: p.date, input: 0, output: 0, total: 0 }
    e.input += p.inputTokens
    e.output += p.outputTokens
    e.total += p.totalTokens
    map.set(p.date, e)
  }
  return Array.from(map.values()).sort((a, b) => a.date.localeCompare(b.date))
}

export default function UsagePage() {
  const [days, setDays] = useState(30)
  const { data, isLoading } = useQuery({
    queryKey: ["usage", days],
    queryFn: () => api.usageSummary(days),
  })

  const dateSeries = data ? aggregateByDate(data.series) : []
  const providerData =
    data?.byProvider.map((p) => ({ name: p.provider, value: p.totalTokens })) ?? []
  const modelData =
    data?.byProvider.flatMap((p) =>
      p.models.map((m) => ({ name: `${p.provider}·${m.model}`, total: m.totalTokens }))
    ) ?? []

  return (
    <PageContainer>
      <PageHeader
        title="用量统计"
        emoji="📊"
        description="精确到每个供应商、每个模型的 token 消耗与调用次数"
        action={
          <Select
            value={String(days)}
            onChange={(e) => setDays(Number(e.target.value))}
            className="h-9 w-32"
          >
            <option value="7">近 7 天</option>
            <option value="30">近 30 天</option>
            <option value="90">近 90 天</option>
          </Select>
        }
      />

      {isLoading ? (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <StatCard label="总调用次数" value={(data?.totalCalls ?? 0).toLocaleString()} />
          <StatCard label="总 Token" value={(data?.totalTokens ?? 0).toLocaleString()} />
          <StatCard
            label="输入 / 输出"
            value={`${(data?.totalInputTokens ?? 0).toLocaleString()} / ${(data?.totalOutputTokens ?? 0).toLocaleString()}`}
          />
          <StatCard
            label="预估花费"
            value={`¥${(data?.totalCost ?? 0).toFixed(2)}`}
            hint="按供应商配置的价格估算"
          />
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>每日 Token 趋势</CardTitle>
          </CardHeader>
          <CardContent>
            {dateSeries.length === 0 ? (
              <EmptyChart />
            ) : (
              <ResponsiveContainer width="100%" height={280}>
                <LineChart data={dateSeries}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                  <XAxis dataKey="date" tick={{ fontSize: 11 }} tickFormatter={(d) => d.slice(5)} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{ borderRadius: 16, border: "1px solid var(--border)" }}
                  />
                  <Legend />
                  <Line type="monotone" dataKey="input" name="输入" stroke={CHART_COLORS[1]} strokeWidth={2.5} dot={false} />
                  <Line type="monotone" dataKey="output" name="输出" stroke={CHART_COLORS[0]} strokeWidth={2.5} dot={false} />
                </LineChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>供应商占比</CardTitle>
          </CardHeader>
          <CardContent>
            {providerData.length === 0 ? (
              <EmptyChart />
            ) : (
              <ResponsiveContainer width="100%" height={280}>
                <PieChart>
                  <Pie data={providerData} dataKey="value" nameKey="name" innerRadius={55} outerRadius={90} paddingAngle={3}>
                    {providerData.map((_, i) => (
                      <Cell key={i} fill={CHART_COLORS[i % CHART_COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip contentStyle={{ borderRadius: 16, border: "1px solid var(--border)" }} />
                  <Legend />
                </PieChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>各模型用量</CardTitle>
        </CardHeader>
        <CardContent>
          {modelData.length === 0 ? (
            <EmptyChart />
          ) : (
            <ResponsiveContainer width="100%" height={Math.max(220, modelData.length * 38)}>
              <BarChart data={modelData} layout="vertical" margin={{ left: 40 }}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.2} horizontal={false} />
                <XAxis type="number" tick={{ fontSize: 11 }} />
                <YAxis type="category" dataKey="name" tick={{ fontSize: 11 }} width={180} />
                <Tooltip contentStyle={{ borderRadius: 16, border: "1px solid var(--border)" }} />
                <Bar dataKey="total" name="Token" radius={[0, 10, 10, 0]}>
                  {modelData.map((_, i) => (
                    <Cell key={i} fill={CHART_COLORS[i % CHART_COLORS.length]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </CardContent>
      </Card>

      {/* 明细表 */}
      <Card>
        <CardHeader>
          <CardTitle>供应商 × 模型 明细</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs text-muted-foreground">
                  <th className="px-3 py-2">供应商</th>
                  <th className="px-3 py-2">模型</th>
                  <th className="px-3 py-2 text-right">调用</th>
                  <th className="px-3 py-2 text-right">输入</th>
                  <th className="px-3 py-2 text-right">输出</th>
                  <th className="px-3 py-2 text-right">合计</th>
                  <th className="px-3 py-2 text-right">花费</th>
                </tr>
              </thead>
              <tbody>
                {data?.byProvider.flatMap((p) =>
                  p.models.map((m) => (
                    <tr key={`${p.provider}-${m.model}`} className="border-b border-border/50">
                      <td className="px-3 py-2 font-semibold">{p.provider}</td>
                      <td className="px-3 py-2 font-mono text-xs">{m.model}</td>
                      <td className="px-3 py-2 text-right">{m.calls}</td>
                      <td className="px-3 py-2 text-right">{m.inputTokens.toLocaleString()}</td>
                      <td className="px-3 py-2 text-right">{m.outputTokens.toLocaleString()}</td>
                      <td className="px-3 py-2 text-right font-semibold">{m.totalTokens.toLocaleString()}</td>
                      <td className="px-3 py-2 text-right">¥{m.cost.toFixed(2)}</td>
                    </tr>
                  ))
                )}
                {(!data || data.byProvider.length === 0) && (
                  <tr>
                    <td colSpan={7} className="px-3 py-8 text-center text-muted-foreground">
                      还没有用量数据，去聊几句吧 🌷
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>
    </PageContainer>
  )
}

function EmptyChart() {
  return (
    <div className="flex h-[200px] flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
      <span className="text-3xl">🫧</span>
      暂无数据
    </div>
  )
}
