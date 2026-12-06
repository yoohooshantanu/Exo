import { useMemo } from 'react'
import { usePlanet, useSpectrum } from '@/hooks/useApi'
import { Link } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import {
  ChartContainer, ChartTooltip, ChartTooltipContent
} from '@/components/ui/chart'
import { AlertTriangle, ArrowRight } from 'lucide-react'
import {
  Radar, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis,
} from 'recharts'
import type { ChartConfig } from '@/components/ui/chart'

const radarConfig = {
  value: { label: 'Score', color: 'var(--chart-1)' },
} satisfies ChartConfig

export default function PlanetDetailPanel({ name }: { name: string }) {
  const { data: planet } = usePlanet(name)
  const { data: spectrum } = useSpectrum(name)

  const esiData = useMemo(() => {
    if (!planet) return []
    const round3 = (v?: number | null) => (v != null && v > 0 ? Number(v.toFixed(3)) : 0)
    return [
      { axis: 'Radius', value: round3(planet.habitability.radius_esi_score) },
      { axis: 'Mass', value: round3(planet.habitability.mass_esi_score) },
      { axis: 'Temp', value: round3(planet.habitability.teq_score) },
      { axis: 'HZ', value: round3(planet.habitability.hz_score) },
      { axis: 'Tidal', value: round3(planet.anomaly_risk.tidal_lock_score) },
      { axis: 'XUV Escape', value: round3(planet.anomaly_risk.xuv_escape_score) },
    ].filter(d => d.value > 0)
  }, [planet])

  if (!planet) {
    return <div className="space-y-3 mt-4">
      {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-4 w-full" />)}
    </div>
  }

  return (
    <div className="space-y-5 mt-4">
      <Link to={`/planets/${encodeURIComponent(name)}`}
        className="text-xs text-chart-1 flex items-center gap-1 hover:underline">
        Full dossier <ArrowRight className="w-3 h-3" />
      </Link>

      <div className="grid grid-cols-2 gap-x-6 gap-y-3">
        {[
          ['Radius', planet.radius_earth, 'R⊕', null],
          ['Mass', planet.mass_earth, 'M⊕', null],
          ['Period', planet.period_days, 'd', null],
          ['SMA', planet.semi_major_axis_au, 'AU', null],
          ['T_eq', planet.eq_temperature_k, 'K', null],
          [
            'Flux (S_eff)',
            planet.habitability.incident_stellar_flux,
            'S⊕',
            planet.habitability.incident_stellar_flux_err,
          ],
        ].map(([label, val, unit, err]) => (
          <div key={label as string}>
            <p className="text-xs text-muted-foreground uppercase tracking-wider">{label as string}</p>
            <p className="font-data text-sm text-foreground">
              {val != null ? Number(val).toFixed(3) : '—'}
              {val != null && err != null && (
                <span className="text-xs text-muted-foreground"> ± {Number(err).toFixed(2)}</span>
              )}
              {unit && <span className="text-xs text-muted-foreground ml-1">{unit as string}</span>}
            </p>
          </div>
        ))}
      </div>

      <Separator />

      <div className="space-y-3">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-xs text-muted-foreground uppercase tracking-wider">Composite (HZ + Struct + Risk)</p>
            <p className="font-data text-2xl text-chart-1 mt-1">
              {planet.habitability.composite_score?.toFixed(4) ?? '—'}
              {planet.habitability.composite_score != null && (
                <span className="text-xs text-muted-foreground ml-1.5">
                  {planet.habitability.composite_score_iqr != null
                    ? `± ${planet.habitability.composite_score_iqr.toFixed(4)}`
                    : '± IQR unknown'}
                </span>
              )}
            </p>
          </div>
          <div className="text-right">
            <p className="text-xs text-muted-foreground uppercase tracking-wider">Classic ESI (Standalone)</p>
            <p className="font-data text-lg text-foreground mt-1">
              {planet.habitability.similarity_score?.toFixed(4) ?? '—'}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {planet.habitability.conservative_hz ? (
            <Badge className="text-[10px] bg-emerald-600/80 text-white">Conservative HZ</Badge>
          ) : planet.habitability.optimistic_hz ? (
            <Badge variant="secondary" className="text-[10px]">Optimistic HZ</Badge>
          ) : planet.habitability.hz_classification ? (
            <Badge variant="outline" className="text-[10px]">
              {planet.habitability.hz_classification.replace('_', ' ').toUpperCase()}
            </Badge>
          ) : null}
          {planet.cluster_name && (
            <Badge variant="secondary" className="text-[10px]">{planet.cluster_name}</Badge>
          )}
          {planet.habitability.mass_estimated_for_esi && (
            <Badge variant="outline" className="text-[10px] border-amber-500/50 text-amber-400">
              Mass Est. for ESI
            </Badge>
          )}
          {planet.habitability.radius_provenance && planet.habitability.radius_provenance !== 'measured' && (
            <Badge variant="outline" className="text-[10px] border-blue-500/50 text-blue-400">
              Rad: {planet.habitability.radius_provenance}
            </Badge>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3 pt-1 text-xs">
          <div>
            <p className="text-muted-foreground">Conservative HZ Prob.</p>
            <p className="font-data text-foreground">
              {planet.habitability.prob_conservative != null
                ? `${(planet.habitability.prob_conservative * 100).toFixed(1)}%`
                : 'Unknown'}
            </p>
          </div>
          <div>
            <p className="text-muted-foreground">Optimistic HZ Prob.</p>
            <p className="font-data text-foreground">
              {planet.habitability.prob_optimistic != null
                ? `${(planet.habitability.prob_optimistic * 100).toFixed(1)}%`
                : 'Unknown'}
            </p>
          </div>
        </div>
      </div>

      {esiData.length > 0 && (
        <>
          <Separator />
          <div>
            <p className="text-xs text-muted-foreground uppercase tracking-wider mb-2">ESI Components</p>
            <ChartContainer config={radarConfig} className="mx-auto aspect-square max-h-[180px]">
              <RadarChart data={esiData} cx="50%" cy="50%" outerRadius="75%">
                <PolarGrid stroke="hsl(var(--muted-foreground)/0.2)" />
                <PolarAngleAxis dataKey="axis" tick={{ fontSize: 10, fill: 'hsl(var(--muted-foreground))' }} />
                <PolarRadiusAxis 
                  type="number" 
                  domain={[0, 1]} 
                  angle={90} 
                  tickCount={6} 
                  tick={false} 
                  stroke="hsl(var(--muted-foreground)/0.2)" 
                />
                <ChartTooltip content={<ChartTooltipContent />} />
                <Radar dataKey="value" fill="var(--chart-1)" fillOpacity={0.25} stroke="var(--chart-1)" strokeWidth={1.5} />
              </RadarChart>
            </ChartContainer>
          </div>
        </>
      )}

      {planet.biosignatures.molecules.length > 0 && (
        <>
          <Separator />
          <div>
            <p className="text-xs text-muted-foreground uppercase tracking-wider mb-2">Detections</p>
            <div className="flex flex-wrap gap-1.5">
              {[...new Set(planet.biosignatures.molecules)].map((m, i) => (
                <Badge key={i} variant="secondary" className="font-data text-xs">{m.toUpperCase()}</Badge>
              ))}
            </div>
          </div>
        </>
      )}

      {spectrum && spectrum.detections.length > 0 && (
        <>
          <Separator />
          <div>
            <p className="text-xs text-muted-foreground uppercase tracking-wider mb-2">Significance</p>
            <div className="space-y-2">
              {[...new Map(spectrum.detections.map(d => [d.molecule, d])).values()].map((det, i) => (
                <div key={i}>
                  <div className="flex items-center justify-between text-xs mb-0.5">
                    <span className="font-data text-foreground">{det.molecule.toUpperCase()}</span>
                    <span className="font-data text-chart-1">{det.detection_sigma.toFixed(1)}σ</span>
                  </div>
                  <div className="h-1 bg-secondary rounded-full overflow-hidden">
                    <div className="h-full rounded-full transition-all duration-700" style={{
                      width: `${Math.min(100, det.detection_sigma * 20)}%`,
                      background: det.detection_sigma >= 3 ? 'var(--destructive)' : 'var(--chart-1)',
                    }} />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}

      {planet.anomaly_risk.anomaly_types.length > 0 && (
        <>
          <Separator />
          <div>
            <p className="text-xs text-muted-foreground uppercase tracking-wider mb-2">Anomalies</p>
            {planet.anomaly_risk.anomaly_types.map((t, i) => (
              <div key={i} className="flex items-center gap-2 text-sm text-muted-foreground py-1">
                <AlertTriangle className="w-3 h-3 text-destructive" /> {t}
              </div>
            ))}
          </div>
        </>
      )}

      <Separator />
      <p className="text-xs text-muted-foreground">{planet.discovery_method} · {planet.discovery_year}</p>
    </div>
  )
}
