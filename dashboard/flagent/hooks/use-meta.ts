"use client"

import { useQuery } from "@tanstack/react-query"

import { api } from "@/lib/api"
import type { Capabilities } from "@/lib/types"

export function useCapabilities() {
  return useQuery({
    queryKey: ["capabilities"],
    queryFn: () => api.capabilities(),
    staleTime: 5 * 60_000,
  })
}

export function useMeta() {
  return useQuery({
    queryKey: ["meta"],
    queryFn: () => api.meta(),
    staleTime: 5 * 60_000,
  })
}

export type { Capabilities }
