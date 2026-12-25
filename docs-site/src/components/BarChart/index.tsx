import React from 'react';
import styles from './styles.module.css';

type Row = {label: string; value: number; note?: string; muted?: boolean};
type Props = {
  title: string;
  /** What the numbers are and where they come from. */
  caption?: string;
  unit?: string;
  rows: Row[];
  /** A dashed limit or target line across all bars. */
  reference?: {value: number; label: string};
  max?: number;
  tableLabel?: string;
};

/** Horizontal bars for one measure. Hover or focus a row for its note; the table view holds the same data. */
export default function BarChart({title, caption, unit = '', rows, reference, max, tableLabel = 'Show as table'}: Props) {
  const top = max ?? Math.max(...rows.map((r) => r.value), reference?.value ?? 0) * 1.02;
  const pct = (v: number) => `${(v / top) * 100}%`;
  const fmt = (v: number) => `${v.toLocaleString('en-US')}${unit ? ` ${unit}` : ''}`;
  return (
    <figure className={styles.chart} aria-label={title}>
      <figcaption className={styles.title}>{title}</figcaption>
      <div className={styles.rows}>
        {rows.map((r) => (
          <div key={r.label} className={styles.row} tabIndex={0} aria-label={`${r.label}: ${fmt(r.value)}. ${r.note ?? ''}`}>
            <span className={styles.label}>{r.label}</span>
            <span className={styles.track}>
              <span className={styles.plot}>
                <span className={r.muted ? styles.barMuted : styles.bar} style={{width: pct(r.value)}} />
                {reference && <span className={styles.reference} style={{left: pct(reference.value)}} />}
              </span>
              <span className={styles.value}>{fmt(r.value)}</span>
            </span>
            {r.note && <span className={styles.tip} role="tooltip">{r.note}</span>}
          </div>
        ))}
      </div>
      {reference && <p className={styles.caption}><span className={styles.refKey} /> {reference.label}: {fmt(reference.value)}</p>}
      {caption && <p className={styles.caption}>{caption}</p>}
      <details className={styles.table}>
        <summary>{tableLabel}</summary>
        <table>
          <tbody>
            {rows.map((r) => <tr key={r.label}><th scope="row">{r.label}</th><td>{fmt(r.value)}</td><td>{r.note}</td></tr>)}
            {reference && <tr><th scope="row">{reference.label}</th><td>{fmt(reference.value)}</td><td /></tr>}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
