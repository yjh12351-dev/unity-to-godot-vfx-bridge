"""CC0-1.0. Author the two examples from numeric primitives, with no input files."""
from pathlib import Path
from math import sqrt
from core.adapter_base import save_json
from core.validation import validate

SAMPLES = Path(__file__).resolve().parents[1]/'examples/cc0-demo-vfx'
FADE = [[0,0],[.07,1],[.32,.94],[.68,.51],[.89,.12],[1,0]]
BLOOM = [[0,.12],[.14,.73],[.35,1],[.72,1.06],[1,1.18]]


def layer(name, pattern, color, dimensions, *, origin=(0,0,0), count=1, start=0,
          span=0, life=1.95, shape='point', radius=0, mode='random', speed=0,
          angle=0, spin=0, twist=0, jitter=0, acceleration=(0,0,0), spread=0,
          pivot=0, opacity=FADE, size=BLOOM, radial=0, vary_speed=0, up=False):
    return dict(id=name, origin_m=list(origin), scale=[1,1,1],
        rotation_xyzw=[-sqrt(.5),0,0,sqrt(.5)] if up else [0,0,0,1],
        initial_euler_deg=[0,0,angle], sub_emitters=[],
        shape=dict(kind=shape, radius_m=radius, mode=mode, cycles_per_s=2.2,
                   spread=spread, align_to_direction=False, arc_deg=360, angle_deg=20),
        emission=dict(start_s=start,span_s=span,count=count,lifetime_s=life,
                      speed_mps=speed,acceleration_mps2=list(acceleration)),
        appearance=dict(color_linear=list(color),opacity=opacity,size=size,size_m=list(dimensions),
            material=dict(blend='add',pattern=pattern,parameters=dict(spin=spin,twist=twist,
                         radial=radial,jitter=jitter,vary_speed=vary_speed))),
        renderer=dict(kind='billboard',pivot=[0,pivot,0],priority=0,sort_bias_m=0,depth_write=False))


def flame():
    base = (0,-1.26,0)
    lift = [[0,.19],[.22,1],[.6,.93],[1,.04]]
    return [
        layer('radiance','halo',(1,.096,.008),(3.1,3.2),origin=(0,-.39,0)),
        layer('tongue','flame',(1.3,.24,.024),(1.88,2.86),origin=base,pivot=.47,size=lift),
        layer('crown','flame',(.87,.092,.008),(.94,2.36),origin=base,pivot=.44,
              count=5,shape='edge',radius=.17,mode='burst_spread',twist=.68,jitter=.24,size=lift),
        layer('whiteheat','flame',(1.5,1,.27),(.94,1.47),origin=base,pivot=.43,size=lift),
        layer('fragments','ember',(.78,.166,.018),(.18,.42),origin=base,pivot=.28,count=32,
              shape='cone',up=True,speed=2.43,span=.95,life=1.04,radius=.14,twist=.72,
              jitter=.94,vary_speed=.42,acceleration=(0,-.72,0),size=[[0,.08],[.16,1],[1,0]]),
        layer('cinders','spark',(2,.83,.17),(.036,.185),origin=base,count=62,
              shape='cone',up=True,speed=3.16,span=1.02,life=1.12,radius=.15,twist=.64,
              jitter=.8,vary_speed=.43,acceleration=(0,-1.26,0)),
        layer('hearth','halo',(1.9,.57,.035),(2.48,.42),origin=base),
        layer('ripple','ring',(1.14,.235,.022),(2.52,.39),origin=base,life=1.85),
        layer('ignition','star',(2.7,1.9,.74),(2,.91),origin=base,life=.75)]


def ring():
    grow = [[0,.23],[.2,.79],[.35,.94],[.68,1.02],[1,1.16]]
    return [
        layer('mist','halo',(.059,.27,.64),(4.15,4.15),life=2.16),
        layer('traces','orbit',(.28,.85,1.88),(3.48,3.48),spin=.42,life=2.2,size=grow),
        layer('boundary','ring',(.25,1.68,2.4),(3.32,3.32),spin=-.59,life=2.21,size=grow),
        layer('inlay','sigil',(.69,.39,1.65),(2.94,2.94),spin=-.25,life=2.18,size=grow),
        layer('petals','sigil',(.2,1.42,1.39),(2.07,2.07),angle=30,spin=.6,life=2.07),
        layer('dial','orbit',(.78,.63,2.1),(1.47,1.47),angle=15,spin=-1.03,life=1.98),
        layer('eye','star',(1.45,2.61,2.73),(1.1,1.5),spin=.68,life=2.05),
        layer('satellites','star',(.5,1.95,2.65),(.23,.47),count=12,shape='circle',
              mode='burst_spread',radius=.27,speed=1.97,radial=1,life=1.43,
              opacity=[[0,0],[.31,.28],[.44,1],[.52,.26],[.61,0],[1,0]]),
        layer('dust','ember',(.65,.73,1.83),(.045,.092),count=72,shape='circle',radius=.39,
              speed=1.15,radial=1,vary_speed=.75,mode='loop',span=.88,life=1.19,jitter=.92)]


def make(name):
    layers = {'FlameCone_CC0':flame,'MagicRing_CC0':ring}[name]()
    ir = dict(version=1,id=name,space='RH_Y_UP_METRES_LINEAR',seed=5237,window_s=5.1,
              camera=dict(position_m=[0,0,6],target_m=[0,0,0],up=[0,1,0],ortho_height_m=4.,pixels=512),
              layers=layers,resources=[],runtime_contracts=[])
    validate(ir)
    return ir


if __name__ == '__main__':
    for name in ('FlameCone_CC0', 'MagicRing_CC0'):
        save_json(SAMPLES/name/'ir.json', make(name))
