import { Html } from "@react-three/drei";
import { CapsuleCollider, CuboidCollider, RigidBody } from "@react-three/rapier";
import { useMemo } from "react";
import { GROUND, shapeFor, skyFor } from "./look";
import type { Instance, Zone } from "./manifest";
import { heightAt, terrainGeometry, type Ground } from "./terrain";

/** One zone: sky, lights, terrain and a placeholder for every instance in it. */
export function ZoneScene({ zone, ground, instances, marks }: {
  zone: Zone;
  ground: Ground;
  instances: Instance[];
  marks: Record<string, string>; // quest markers shown before names: "!" offers a quest, "?" is where to go
}) {
  const geometry = useMemo(() => terrainGeometry(ground), [ground]);
  const sky = skyFor(zone.sky_preset);
  const soil = GROUND[zone.biome] ?? "#7a7a7a";
  return (
    <>
      <color attach="background" args={[sky.color]} />
      <fog attach="fog" args={[sky.color, 40, zone.terrain.size]} />
      <hemisphereLight args={[sky.color, soil, 0.6 * sky.light]} />
      <directionalLight position={[30, 50, 20]} intensity={sky.light} />
      <RigidBody type="fixed" colliders="trimesh">
        <mesh geometry={geometry}>
          <meshStandardMaterial color={soil} flatShading />
        </mesh>
      </RigidBody>
      {instances.map((instance) =>
        instance.type === "area" ? (
          <AreaLabel key={instance.id} area={instance} ground={ground} />
        ) : (
          <Placeholder key={instance.id} instance={instance} ground={ground} mark={marks[instance.id]} />
        ),
      )}
    </>
  );
}

/** A solid capsule or box standing on the terrain, labelled with the entity's name and quest marker. */
function Placeholder({ instance, ground, mark }: { instance: Instance; ground: Ground; mark?: string }) {
  const shape = shapeFor(instance);
  const [x, , z] = instance.position;
  const r = shape.width / 2;
  const centre: [number, number, number] = [0, shape.height / 2, 0];
  return (
    <RigidBody
      type="fixed"
      colliders={false}
      position={[x, heightAt(ground, x, z), z]}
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
        <div className="label">{mark && <b className="quest">{mark} </b>}{instance.name}</div>
      </Html>
    </RigidBody>
  );
}

/** An area's name floating high above its centre, readable from anywhere so the player can find it. */
function AreaLabel({ area, ground }: { area: Instance; ground: Ground }) {
  const [x, , z] = area.position;
  return (
    <Html position={[x, heightAt(ground, x, z) + 8, z]} center>
      <div className="area-label">{area.name}</div>
    </Html>
  );
}
