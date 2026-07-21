import { useRef } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useTexture } from "@react-three/drei";
import * as THREE from "three";

export const documentScannerConfig = {
  meshDensity: [128, 128] as [number, number],
  displacementScale: 0.15, // set to 0 (or press F in App) to flatten for accurate reading
  ambientIntensity: 1.65, // bright base fill so the WHOLE scan is readable, not just under the cursor
  lightIntensity: 1.8, // blue cursor light is now an accent on top of the bright base, not the only source
  lightColor: "#2563EB",
  cursorLerpSpeed: 0.1,
} as const;

function ScannerMesh({ url, displace }: { url: string; displace: number }) {
  const [map, disp] = useTexture([url, url]);
  const light = useRef<THREE.PointLight>(null!);
  const target = useRef(new THREE.Vector3(0, 0, 1.4));
  const { viewport, pointer } = useThree();

  useFrame(() => {
    target.current.set((pointer.x * viewport.width) / 2, (pointer.y * viewport.height) / 2, 1.4);
    light.current?.position.lerp(target.current, documentScannerConfig.cursorLerpSpeed);
  });

  const img = map.image as { width: number; height: number } | undefined;
  const aspect = img ? img.width / img.height : 0.72;
  const h = 6.4;
  const w = h * aspect;

  return (
    <>
      <ambientLight intensity={documentScannerConfig.ambientIntensity} />
      <pointLight
        ref={light}
        intensity={documentScannerConfig.lightIntensity}
        color={documentScannerConfig.lightColor}
        distance={16}
        decay={2}
      />
      <mesh>
        <planeGeometry args={[w, h, documentScannerConfig.meshDensity[0], documentScannerConfig.meshDensity[1]]} />
        <meshStandardMaterial map={map} displacementMap={disp} displacementScale={displace} color="#ffffff" roughness={0.85} metalness={0.04} />
      </mesh>
    </>
  );
}

/**
 * Full-bleed volumetric scanner. The image is both `map` and `displacementMap`;
 * a PointLight lerps toward the cursor, raising the "ink" under it.
 * `key={url}` forces a clean texture swap when the document changes.
 */
export function DocumentScanner({ url, displace }: { url: string; displace: number }) {
  return (
    <Canvas key={url} camera={{ position: [0, 0, 7.5], fov: 42 }} dpr={[1, 2]} gl={{ antialias: true }}>
      <color attach="background" args={["#000000"]} />
      <ScannerMesh url={url} displace={displace} />
    </Canvas>
  );
}
