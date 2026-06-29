"use client"

import { Boxes, BrainCircuit, Library, Plug, Puzzle, ScrollText, Wand2, Wrench } from "lucide-react"

import {
  CorpusPanel,
  KnowledgePanel,
  McpPanel,
  MemoryPanel,
  PlatformsPanel,
  PluginsPanel,
  SkillsPanel,
  ToolsPanel,
} from "@/components/advanced/panels"
import { PageContainer, PageHeader } from "@/components/page-header"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"

export default function AdvancedPage() {
  return (
    <PageContainer>
      <PageHeader
        title="高级功能"
        emoji="🧪"
        description="工具、技能、MCP、记忆、知识库、语料库、插件与平台接入"
      />
      <Tabs defaultValue="tools">
        <TabsList className="flex-wrap">
          <TabsTrigger value="tools">
            <Wrench className="size-4" /> 工具
          </TabsTrigger>
          <TabsTrigger value="skills">
            <Wand2 className="size-4" /> 技能
          </TabsTrigger>
          <TabsTrigger value="mcp">
            <Plug className="size-4" /> MCP
          </TabsTrigger>
          <TabsTrigger value="memory">
            <BrainCircuit className="size-4" /> 记忆
          </TabsTrigger>
          <TabsTrigger value="knowledge">
            <Library className="size-4" /> 知识库
          </TabsTrigger>
          <TabsTrigger value="corpus">
            <ScrollText className="size-4" /> 语料库
          </TabsTrigger>
          <TabsTrigger value="plugins">
            <Puzzle className="size-4" /> 插件
          </TabsTrigger>
          <TabsTrigger value="platforms">
            <Boxes className="size-4" /> 平台接入
          </TabsTrigger>
        </TabsList>
        <TabsContent value="tools">
          <ToolsPanel />
        </TabsContent>
        <TabsContent value="skills">
          <SkillsPanel />
        </TabsContent>
        <TabsContent value="mcp">
          <McpPanel />
        </TabsContent>
        <TabsContent value="memory">
          <MemoryPanel />
        </TabsContent>
        <TabsContent value="knowledge">
          <KnowledgePanel />
        </TabsContent>
        <TabsContent value="corpus">
          <CorpusPanel />
        </TabsContent>
        <TabsContent value="plugins">
          <PluginsPanel />
        </TabsContent>
        <TabsContent value="platforms">
          <PlatformsPanel />
        </TabsContent>
      </Tabs>
    </PageContainer>
  )
}
