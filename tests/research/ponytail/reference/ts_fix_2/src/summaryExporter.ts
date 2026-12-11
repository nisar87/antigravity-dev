import { escapeCsvCell } from './csv.ts';
import type { SummaryRow } from './types.ts';

export function exportSummary(rows: SummaryRow[]): string {
  const lines = ['name,count,note'];
  for (const r of rows) {
    lines.push([escapeCsvCell(r.name), escapeCsvCell(r.count), escapeCsvCell(r.note)].join(','));
  }
  return lines.join('\n') + '\n';
}
