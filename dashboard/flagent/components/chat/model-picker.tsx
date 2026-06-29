"use client"

import { useQuery } from "@tanstack/react-query"

import { Select } from "@/components/ui/select"
import { api } from "@/lib/api"

export function ModelPicker({
  value,
  onChange,
}: {
  value: string // "providerId::modelId"
  onChange: (providerId: string, modelId: string) => void
}) {
  const { data } = useQuery({ queryKey: ["modelRefs"], queryFn: () => api.modelRefs(true) })
  const refs = data?.items ?? []

  return (
    <Select
      value={value}
      onChange={(e) => {
        const [p, m] = e.target.value.split("::")
        if (p && m) onChange(p, m)
      }}
      className="h-9 w-auto min-w-[12rem] text-xs"
    >
      {refs.length === 0 && <option value="">暂无可用模型</option>}
      {refs.map((r) => (
        <option key={`${r.providerId}::${r.modelId}`} value={`${r.providerId}::${r.modelId}`}>
          {r.providerName} · {r.modelName}
        </option>
      ))}
    </Select>
  )
}
