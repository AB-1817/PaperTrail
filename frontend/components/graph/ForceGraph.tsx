"use client";

import { useMemo } from "react";
import type { GraphEdge, GraphNode } from "@/lib/api/client";

const WIDTH = 900;
const HEIGHT = 560;
const STEPS = 300;

interface Point {
  x: number;
  y: number;
}

/**
 * A small force layout: nodes repel, edges pull, and everything is drawn towards the
 * centre. Starting positions are fixed, so the same graph always looks the same.
 */
export function layout(nodes: GraphNode[], edges: GraphEdge[]): Map<string, Point> {
  const points = nodes.map((node, i) => {
    const angle = (2 * Math.PI * i) / Math.max(nodes.length, 1);
    const radius = node.is_seed ? 0 : 200;
    return { x: radius * Math.cos(angle), y: radius * Math.sin(angle) };
  });
  const index = new Map(nodes.map((node, i) => [node.id, i]));
  const links = edges
    .map((e) => [index.get(e.source), index.get(e.target)])
    .filter((pair): pair is [number, number] => pair[0] !== undefined && pair[1] !== undefined);

  for (let step = 0; step < STEPS; step += 1) {
    const heat = 12 * (1 - step / STEPS) + 0.5;
    const force = points.map((p) => ({ x: -p.x * 0.01, y: -p.y * 0.01 }));
    for (let a = 0; a < points.length; a += 1) {
      for (let b = a + 1; b < points.length; b += 1) {
        const dx = points[a].x - points[b].x || 0.01;
        const dy = points[a].y - points[b].y || 0.01;
        const squared = Math.max(dx * dx + dy * dy, 25);
        const push = 5000 / squared;
        force[a].x += (dx / Math.sqrt(squared)) * push;
        force[a].y += (dy / Math.sqrt(squared)) * push;
        force[b].x -= (dx / Math.sqrt(squared)) * push;
        force[b].y -= (dy / Math.sqrt(squared)) * push;
      }
    }
    for (const [a, b] of links) {
      const dx = points[b].x - points[a].x;
      const dy = points[b].y - points[a].y;
      const distance = Math.sqrt(dx * dx + dy * dy) || 0.01;
      const pull = (distance - 110) * 0.04;
      force[a].x += (dx / distance) * pull;
      force[a].y += (dy / distance) * pull;
      force[b].x -= (dx / distance) * pull;
      force[b].y -= (dy / distance) * pull;
    }
    points.forEach((p, i) => {
      const length = Math.sqrt(force[i].x ** 2 + force[i].y ** 2) || 1;
      const move = Math.min(length, heat);
      p.x += (force[i].x / length) * move;
      p.y += (force[i].y / length) * move;
    });
  }
  return new Map(nodes.map((node, i) => [node.id, points[i]]));
}

function fill(node: GraphNode): string {
  if (node.is_seed) return "var(--color-primary)";
  if (node.type === "topic") return "#b98a2f";
  return node.open_access ? "#6b7f3a" : "var(--color-ash)";
}

export function ForceGraph({
  nodes,
  edges,
  selected,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const points = useMemo(() => layout(nodes, edges), [nodes, edges]);
  const all = [...points.values()];
  const xs = all.map((p) => p.x);
  const ys = all.map((p) => p.y);
  const pad = 80;
  const minX = Math.min(...xs, -WIDTH / 4) - pad;
  const minY = Math.min(...ys, -HEIGHT / 4) - pad;
  const width = Math.max(...xs, WIDTH / 4) + pad - minX;
  const height = Math.max(...ys, HEIGHT / 4) + pad - minY;

  return (
    <svg
      viewBox={`${minX} ${minY} ${width} ${height}`}
      className="w-full h-[560px]"
      role="group"
      aria-label={`Graph with ${nodes.length} nodes and ${edges.length} edges`}
    >
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="19" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M0,0 L10,5 L0,10 z" fill="var(--color-ash)" />
        </marker>
      </defs>
      {edges.map((edge) => {
        const from = points.get(edge.source);
        const to = points.get(edge.target);
        if (!from || !to) return null;
        const cites = edge.type === "cites";
        return (
          <line
            key={`${edge.source}-${edge.target}-${edge.type}`}
            x1={from.x}
            y1={from.y}
            x2={to.x}
            y2={to.y}
            stroke="var(--color-ash)"
            strokeOpacity={cites ? 0.7 : 0.35}
            strokeDasharray={cites ? undefined : "4 4"}
            markerEnd={cites ? "url(#arrow)" : undefined}
          />
        );
      })}
      {nodes.map((node) => {
        const p = points.get(node.id)!;
        const active = selected === node.id;
        return (
          <g
            key={node.id}
            role="button"
            tabIndex={0}
            aria-label={node.title}
            aria-pressed={active}
            onClick={() => onSelect(node.id)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(node.id);
              }
            }}
            className="cursor-pointer"
            data-testid={`node-${node.type}`}
          >
            <circle
              cx={p.x}
              cy={p.y}
              r={node.is_seed ? 12 : 8}
              fill={fill(node)}
              stroke={active ? "var(--color-ink)" : "none"}
              strokeWidth={2}
            />
            <text x={p.x} y={p.y + 22} textAnchor="middle" fontSize={11} fill="var(--color-stone)">
              {node.title.length > 28 ? `${node.title.slice(0, 27)}…` : node.title}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
