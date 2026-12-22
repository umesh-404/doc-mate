"use client";

import { useMemo } from "react";
import { encode } from "uqr";

/**
 * QR code rendered locally as SVG (uqr, zero-dependency encoder). Nothing is
 * sent to a third-party service: the otpauth URI holds a TOTP secret.
 * Always dark modules on white with a 4-module quiet zone, as scanners
 * expect, regardless of the app theme.
 */
export function QrCode({ value, label, size = 192 }: { value: string; label: string; size?: number }) {
  const path = useMemo(() => {
    const qr = encode(value, { ecc: "M", border: 4 });
    let d = "";
    qr.data.forEach((row, y) => {
      row.forEach((on, x) => {
        if (on) d += `M${x} ${y}h1v1h-1z`;
      });
    });
    return { d, n: qr.size };
  }, [value]);
  return (
    <svg
      role="img"
      aria-label={label}
      width={size}
      height={size}
      viewBox={`0 0 ${path.n} ${path.n}`}
      shapeRendering="crispEdges"
      className="rounded-[4px] border border-line"
      data-testid="qr-code"
    >
      <rect width={path.n} height={path.n} fill="#ffffff" />
      <path d={path.d} fill="#000000" />
    </svg>
  );
}
