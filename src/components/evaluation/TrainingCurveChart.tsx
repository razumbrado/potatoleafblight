import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { AXIS_TICK, ChartFrame, ChartTooltip, GRID_STROKE } from '@/components/analytics/ChartParts';
import type { TrainingHistory } from '@/types';
import { formatPercent } from '@/utils/format';

/** Not the disease colours, so training / validation cannot be confused with Early / Late Blight. */
const CURVES = [
  { key: 'training', label: 'Training', color: 'rgb(var(--curve-training))', dash: undefined },
  { key: 'validation', label: 'Validation', color: 'rgb(var(--curve-validation))', dash: '6 4' },
] as const;

export function CurveLegend() {
  return (
    <ul className="flex flex-wrap items-center gap-x-5 gap-y-1.5" aria-label="Chart legend">
      {CURVES.map((curve) => (
        <li key={curve.key} className="flex items-center gap-2 text-sm font-medium text-ink-muted">
          <svg width="22" height="8" aria-hidden>
            <line x1="0" y1="4" x2="22" y2="4" stroke={curve.color} strokeWidth="2" strokeDasharray={curve.dash} />
          </svg>
          {curve.label}
        </li>
      ))}
    </ul>
  );
}

/** Training and validation values of every epoch, exactly as recorded by train_model.py. */
export function TrainingCurveChart({ history, metric }: { history: TrainingHistory; metric: 'accuracy' | 'loss' }) {
  const data = history.stages
    .flatMap((stage) =>
      stage.history[metric].map((value, index) => ({ training: value, validation: stage.history[`val_${metric}`][index] })),
    )
    .map((point, index) => ({ epoch: index + 1, ...point }));
  const fineTuningStart = history.stages[0].epochs_run + 0.5;
  const format = (value: number) => (metric === 'accuracy' ? formatPercent(value) : value.toFixed(4));
  const values = data.flatMap((point) => [point.training, point.validation]);
  // Evenly spaced, round tick values: every 5 % for accuracy, every 0.1 for loss, every 5 epochs.
  const step = metric === 'accuracy' ? 5 : 10;
  const low = metric === 'accuracy' ? Math.floor((Math.min(...values) * 100) / step) * step : 0;
  const high = metric === 'accuracy' ? 100 : Math.ceil((Math.max(...values) * 100) / step) * step;
  const yTicks = Array.from({ length: (high - low) / step + 1 }, (_, index) => (low + index * step) / 100);
  const xTicks = [1, ...data.map((point) => point.epoch).filter((epoch) => epoch % 5 === 0)];

  return (
    <div role="img" aria-label={`Training and validation ${metric} for ${data.length} epochs`} data-testid={`curve-${metric}`}>
      <ChartFrame height={280}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 22, right: 12, bottom: 18, left: 0 }}>
            <CartesianGrid stroke={GRID_STROKE} vertical={false} />
            <XAxis
              dataKey="epoch"
              type="number"
              domain={[1, data.length]}
              ticks={xTicks}
              tick={AXIS_TICK}
              tickLine={false}
              axisLine={{ stroke: GRID_STROKE }}
              tickMargin={8}
              label={{ value: 'Epoch', position: 'insideBottom', offset: -14, fontSize: 12, fill: 'rgb(var(--ink-faint))' }}
            />
            <YAxis
              domain={[low / 100, high / 100]}
              ticks={yTicks}
              interval={0}
              tickFormatter={(value: number) => (metric === 'accuracy' ? `${Math.round(value * 100)}%` : value.toFixed(2))}
              tick={AXIS_TICK}
              tickLine={false}
              axisLine={false}
              width={48}
            />
            <Tooltip
              cursor={{ stroke: 'rgb(var(--line-strong))', strokeWidth: 1 }}
              content={({ active, label, payload }) => (
                <ChartTooltip
                  active={active}
                  label={`Epoch ${label}`}
                  showTotal={false}
                  payload={payload?.map((entry) => ({
                    dataKey: String(entry.dataKey),
                    name: entry.name,
                    color: entry.color,
                    value: format(Number(entry.value)),
                  }))}
                />
              )}
            />
            <ReferenceLine
              x={fineTuningStart}
              stroke="rgb(var(--ink-faint))"
              strokeWidth={1}
              label={{ value: 'Fine-tuning starts', position: 'top', fontSize: 12, fill: 'rgb(var(--ink-muted))' }}
            />
            {CURVES.map((curve) => (
              <Line
                key={curve.key}
                type="linear"
                dataKey={curve.key}
                name={curve.label}
                stroke={curve.color}
                strokeWidth={2}
                strokeDasharray={curve.dash}
                dot={false}
                activeDot={{ r: 5, stroke: 'rgb(var(--surface))', strokeWidth: 2 }}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </ChartFrame>
    </div>
  );
}
