import { Html } from "@react-three/drei";
import { CapsuleCollider, CuboidCollider, RigidBody } from "@react-three/rapier";
import { useMemo } from "react";
import { shapeFor } from "./look";
import type { Instance, Look, Zone } from "./manifest";
import { heightAt, terrainGeometry, type Ground } from "./terrain";

/** Where the sun sits, 100 m out along its compass direction and elevation (north is -z). */
function sunAt(look: Look): [number, number, number] {
  const az = (look.sun_azimuth * Math.PI) / 180, el = (look.sun_elevation * Math.PI) / 180;
  return [100 * Math.sin(az) * Math.cos(el), 100 * Math.sin(el), -100 * Math.cos(az) * Math.cos(el)];
}

/** One zone: sky, lights, terrain with its lakes, and a placeholder for every instance in it. */
export function ZoneScene({ zone, ground, instances, marks }: {
  zone: Zone;
  ground: Ground;
  instances: Instance[];
  marks: Record<string, string>; // quest markers shown before names: "!" offers a quest, "?" is where to go
}) {
  const geometry = useMemo(() => terrainGeometry(ground), [ground]);
  const look = ground.look;
  return (
    <>
      <color attach="background" args={[look.sky]} />
      <fog attach="fog" args={[look.sky, 40, look.fog || zone.terrain.size]} />
      <hemisphereLight args={[look.sky, look.ground, 0.6 * look.sun]} />
      <directionalLight position={sunAt(look)} intensity={look.sun} />
      <RigidBody type="fixed" colliders="trimesh">
        <mesh geometry={geometry}>
          <meshStandardMaterial vertexColors flatShading />
        </mesh>
      </RigidBody>
      {ground.features.map((f, i) =>
        f.kind === "lake" ? (
          <mesh key={i} position={[f.points[0].x, ground.levels[i], f.points[0].z]} rotation-x={-Math.PI / 2}>
            <circleGeometry args={[f.width, 48]} />
            <meshStandardMaterial color={look.water} transparent opacity={0.85} />
          </mesh>
        ) : null,
      )}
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
