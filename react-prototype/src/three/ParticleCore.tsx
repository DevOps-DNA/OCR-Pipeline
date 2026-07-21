import { useMemo, useRef } from "react";
import { useFrame } from "@react-three/fiber";
import * as THREE from "three";
import type { ReviewStatus } from "../types";

export const particleCoreConfig = {
  count: 4000,
  idleColor: "#FFFFFF", // resting = faint white specks; must NOT compete with the numbers
  activeColor: "#22D3EE", // luminous cyan — the smooth DNA only forms on a decision (MATCH)
  errorColor: "#FFFFFF", // shatter flash on ERROR
  idleSize: 0.012,
  activeSize: 0.032,
  idleOpacity: 0.45,
  activeOpacity: 0.95,
  physics: { idleDrift: 0.002, snapSpeed: 0.08, repelForce: 0.5 },
} as const;

/** Double-helix home positions: two strands base-paired around a vertical axis. */
function helixTargets(count: number): Float32Array {
  const a = new Float32Array(count * 3);
  for (let i = 0; i < count; i++) {
    const t = i / count;
    const strand = i % 2 === 0 ? 0 : Math.PI;
    const angle = t * Math.PI * 14 + strand;
    a[i * 3] = Math.cos(angle) * 1.35;
    a[i * 3 + 1] = (t - 0.5) * 7;
    a[i * 3 + 2] = Math.sin(angle) * 1.35;
  }
  return a;
}

/**
 * Particle validation core. RESTING (IDLE): faint, small white specks drifting as
 * loose noise — deliberately quiet so the reviewer can read the extracted number.
 * MATCH (a decision was made): particles snap into a smooth, glowing cyan double
 * helix and spin. ERROR: bounded shatter outward, flash white. Size/opacity/colour
 * are animated per frame so the bright DNA only exists during a verdict, never at
 * rest. All buffers preallocated; useFrame mutates in place (no per-frame alloc).
 */
export function ParticleCore({ status }: { status: ReviewStatus }) {
  const pts = useRef<THREE.Points>(null!);
  const mat = useRef<THREE.PointsMaterial>(null!);
  const N = particleCoreConfig.count;

  // base = loose random cloud (the resting shape). helix = the decision shape.
  const base = useMemo(() => {
    const a = new Float32Array(N * 3);
    for (let i = 0; i < N * 3; i++) a[i] = (Math.random() - 0.5) * 3.6;
    return a;
  }, [N]);
  const positions = useMemo(() => base.slice(), [base]);
  const helix = useMemo(() => helixTargets(N), [N]);
  const exploded = useMemo(() => base.map((v) => v * 3.4) as Float32Array, [base]);

  const cIdle = useMemo(() => new THREE.Color(particleCoreConfig.idleColor), []);
  const cActive = useMemo(() => new THREE.Color(particleCoreConfig.activeColor), []);
  const cError = useMemo(() => new THREE.Color(particleCoreConfig.errorColor), []);
  const tmp = useMemo(() => new THREE.Color(), []);

  useFrame((state) => {
    const p = positions;
    const t = state.clock.elapsedTime;
    const { snapSpeed, repelForce, idleDrift } = particleCoreConfig.physics;
    const c = particleCoreConfig;

    let targetSize: number = c.idleSize;
    let targetOpacity: number = c.idleOpacity;

    if (status === "MATCH") {
      for (let i = 0; i < N; i++) {
        const ix = i * 3;
        p[ix] += (helix[ix] - p[ix]) * snapSpeed;
        p[ix + 1] += (helix[ix + 1] - p[ix + 1]) * snapSpeed;
        p[ix + 2] += (helix[ix + 2] - p[ix + 2]) * snapSpeed;
      }
      if (pts.current) pts.current.rotation.y += 0.012;
      tmp.copy(cActive);
      targetSize = c.activeSize;
      targetOpacity = c.activeOpacity;
    } else if (status === "ERROR") {
      const k = repelForce * 0.18;
      for (let i = 0; i < N; i++) {
        const ix = i * 3;
        p[ix] += (exploded[ix] - p[ix]) * k;
        p[ix + 1] += (exploded[ix + 1] - p[ix + 1]) * k;
        p[ix + 2] += (exploded[ix + 2] - p[ix + 2]) * k;
      }
      tmp.copy(cError);
      targetSize = c.activeSize * 0.7;
      targetOpacity = 0.9;
    } else {
      // IDLE: loose noise drift back toward the resting cloud — quiet by design.
      for (let i = 0; i < N; i++) {
        const ix = i * 3;
        p[ix] += Math.sin(t * 0.5 + i) * idleDrift + (base[ix] - p[ix]) * 0.01;
        p[ix + 1] += Math.cos(t * 0.4 + i) * idleDrift + (base[ix + 1] - p[ix + 1]) * 0.01;
        p[ix + 2] += Math.sin(t * 0.3 + i) * idleDrift + (base[ix + 2] - p[ix + 2]) * 0.01;
      }
      if (pts.current) pts.current.rotation.y += 0.0007;
      tmp.copy(cIdle);
    }

    const g = pts.current?.geometry as THREE.BufferGeometry | undefined;
    if (g) (g.attributes.position as THREE.BufferAttribute).needsUpdate = true;
    if (mat.current) {
      mat.current.color.lerp(tmp, 0.12);
      mat.current.size += (targetSize - mat.current.size) * 0.15;
      mat.current.opacity += (targetOpacity - mat.current.opacity) * 0.15;
    }
  });

  return (
    <points ref={pts}>
      <bufferGeometry>
        <bufferAttribute attach="attributes-position" count={N} array={positions} itemSize={3} />
      </bufferGeometry>
      <pointsMaterial
        ref={mat}
        size={particleCoreConfig.idleSize}
        color={particleCoreConfig.idleColor}
        sizeAttenuation
        transparent
        opacity={particleCoreConfig.idleOpacity}
        depthWrite={false}
        blending={THREE.AdditiveBlending}
      />
    </points>
  );
}
