import { Html } from "@react-three/drei";
import { CapsuleCollider, CuboidCollider, RigidBody } from "@react-three/rapier";
import { useMemo } from "react";
import { GROUND, shapeFor, skyFor } from "./look";
import type { Instance, Terrain, Zone } from "./manifest";
import { heightAt, terrainGeometry } from "./terrain";

/** One zone: sky, lights, terrain and a placeholder for every instance in it. */
export function ZoneScene({ zone, instances }: { zone: Zone; instances: Instance[] }) {
  const geometry = useMemo(() => terrainGeometry(zone.terrain), [zone.terrain]);
  const sky = skyFor(zone.sky_preset);
  const ground = GROUND[zone.biome] ?? "#7a7a7a";
  return (
    <>
      <color attach="background" args={[sky.color]} />
      <fog attach="fog" args={[sky.color, 40, zone.terrain.size]} />
      <hemisphereLight args={[sky.color, ground, 0.6 * sky.light]} />
      <directionalLight position={[30, 50, 20]} intensity={sky.light} />
      <RigidBody type="fixed" colliders="trimesh">
        <mesh geometry={geometry}>
          <meshStandardMaterial color={ground} flatShading />
        </mesh>
      </RigidBody>
      {instances.map((instance) => (
        <Placeholder key={instance.id} instance={instance} terrain={zone.terrain} />
      ))}
    </>
  );
}

/** A solid capsule or box standing on the terrain, labelled with the entity's name. */
function Placeholder({ instance, terrain }: { instance: Instance; terrain: Terrain }) {
  const shape = shapeFor(instance);
  const [x, , z] = instance.position;
  const r = shape.width / 2;
  const centre: [number, number, number] = [0, shape.height / 2, 0];
  return (
    <RigidBody
      type="fixed"
      colliders={false}
      position={[x, heightAt(terrain, x, z), z]}
      rotation={[0, (instance.rotation_y * Math.PI) / 180, 0]}
    >
      {shape.kind === "capsule" ? (
        <>
          <CapsuleCollider args={[shape.height / 2 - r, r]} position={centre} />
          <mesh position={centre}>
            <capsuleGeometry args={[r, shape.height - 2 * r]} />
            <meshStandardMaterial color={shape.color} />
          </mesh>
        </>
      ) : (
        <>
          <CuboidCollider args={[r, shape.height / 2, r]} position={centre} />
          <mesh position={centre}>
            <boxGeometry args={[shape.width, shape.height, shape.width]} />
            <meshStandardMaterial color={shape.color} />
          </mesh>
        </>
      )}
      <Html position={[0, shape.height + 0.4, 0]} center distanceFactor={12}>
        <div className="label">{instance.name}</div>
      </Html>
    </RigidBody>
  );
}
