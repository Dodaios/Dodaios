"""Generate Canopy's UE materials. The build supplies the two linear relief maps."""

import unreal as u

E = u.MaterialEditingLibrary
A = u.EditorAssetLibrary
P = u.MaterialProperty
ROOT = "/Game/Surfaces"


def setp(obj, **props):
    for k, v in props.items():
        obj.set_editor_property(k, v)
    return obj


class Surface:
    def __init__(self, title, *, unlit=False, glass=False, mask=False):
        self.title = title
        self.mat = (
            A.load_asset(ROOT + "/" + title) if A.does_asset_exist(ROOT + "/" + title) else None
        )
        if not self.mat:
            self.mat = u.AssetToolsHelpers.get_asset_tools().create_asset(
                title, ROOT, u.Material, u.MaterialFactoryNew()
            )
        E.delete_all_material_expressions(self.mat)
        setp(
            self.mat,
            two_sided=True,
            tangent_space_normal=False,
            blend_mode=u.BlendMode.BLEND_TRANSLUCENT
            if glass
            else u.BlendMode.BLEND_MASKED
            if mask
            else u.BlendMode.BLEND_OPAQUE,
            shading_model=u.MaterialShadingModel.MSM_UNLIT
            if unlit
            else u.MaterialShadingModel.MSM_DEFAULT_LIT,
        )
        E.set_base_material_usage(self.mat, u.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
        self.row = 0
        if glass:
            setp(
                self.mat,
                screen_space_reflections=True,
                translucency_lighting_mode=u.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING,
            )

    def expr(self, cls, **opts):
        self.row += 1
        return setp(
            E.create_material_expression(
                self.mat, getattr(u, "MaterialExpression" + cls), -1450, self.row * 205
            ),
            **opts,
        )

    def param(self, label, default):
        return self.expr("ScalarParameter", parameter_name=label, default_value=float(default))

    def function(self, target, n, code, **inputs):
        pins = [setp(u.CustomInput(), input_name=k) for k in inputs]
        expr = self.expr(
            "Custom",
            description=target,
            inputs=pins,
            code=code,
            output_type=getattr(u.CustomMaterialOutputType, "CMOT_FLOAT" + str(n)),
        )
        for key, source in inputs.items():
            if not E.connect_material_expressions(source, "", expr, key):
                raise RuntimeError("Unconnected shader input: " + key)
        return expr

    def shader(self, target, n, code, **inputs):
        expr = self.function(target, n, code, **inputs)
        if not E.connect_material_property(expr, "", getattr(P, "MP_" + target)):
            raise RuntimeError("Unconnected shader output: " + target)
        return expr

    def write(self):
        E.layout_material_expressions(self.mat)
        if not A.save_loaded_asset(self.mat, False):
            raise RuntimeError(self.title)
        u.log("CANOPY saved " + self.title)


NOISE = """
struct Marble {
    float2 fade(float2 f) {return f*f*(3.0-2.0*f);}
    float hash(float2 u) {
        float3 v=frac(u.xyx*float3(.1031,.1030,.0973));
        v+=dot(v,v.yzx+33.33);
        return frac((v.x+v.y)*v.z);
    }
    float n(float2 p) {
        float2 i=floor(p),f=fade(frac(p));
        return lerp(lerp(hash(i),hash(i+float2(1,0)),f.x),
                    lerp(hash(i+float2(0,1)),hash(i+float2(1,1)),f.x),f.y);
    }
    float band(float z) {
        return sin(z)*saturate(1.0-fwidth(z)*.26);
    }
    // The same depressions govern diffuse absorption, gloss and ripple depth.
    float pool(float2 p) {
        float grade=n(p*.49)+.23*n(p*2.7)+.07*n(p*11.);
        return smoothstep(.49,.68,grade);
    }
    float grain(float2 p) {
        float2 v=p*float2(5.,.53);
        float annual=v.x+n(v)*.84+.21*n(v*2.9);
        return band(annual*12.)*.65+band(annual*28.)*.35;
    }
    float chips(float2 p, float footprint) {
        float2 cell=floor(p);
        float2 delta=frac(p)-.5+.43*(float2(hash(cell),hash(cell+7.))-.5);
        float radius=.07+.21*hash(cell-13.);
        float edge=max(.025,footprint*.5);
        float fleck=1.-smoothstep(radius-edge,radius+edge,length(delta));
        return (hash(cell+21.)-.57)*fleck*(1.-smoothstep(.26,.78,footprint));
    }
};
Marble g;
"""
DETAIL = """
int k=(int)(Info.x+.5);
float3 local=Local.xyz*.01;
float3 plane=abs(cross(ddx(local),ddy(local)));
float2 st=plane.z>max(plane.x,plane.y)?local.xy:(plane.x>plane.y?local.yz:local.xz);
bool timber=k==3 || k==9 || k==14;
float2 tile=timber?float2(.65,.39):k==1?float2(6.,.76):
            k==0 || k==8?float2(4.,4.):k==6?float2(5.,2.):float2(1.05,1.05);
float2 uv=st*tile, dx=ddx(uv), dy=ddy(uv);
float gain=Amount*(1.-smoothstep(.012,.062,max(length(dx),length(dy))));
[branch] if(gain<=0. || k==7 || k==10 || k==12) return float4(0.,0.,0.,0.);
float4 sampleField;
[branch] if(timber)
    sampleField=Texture2DSampleGrad(Boards,BoardsSampler,uv,dx,dy);
else
    sampleField=Texture2DSampleGrad(Grit,GritSampler,uv,dx,dy);
// RG: signed slope, B: pigment, A: roughness. The same pore catches
// a highlight and a diffuse shadow, even at grazing incidence.
return (sampleField-128./255.)*gain;
"""


def detail(m, info, local):
    default = u.load_asset("/Engine/EngineResources/DefaultTexture.DefaultTexture")
    return m.function(
        "Instance surface relief",
        4,
        DETAIL,
        Info=info,
        Local=local,
        Amount=m.param("Relief", 0.0),
        Boards=m.expr("TextureObjectParameter", parameter_name="Timber", texture=default),
        Grit=m.expr("TextureObjectParameter", parameter_name="Mineral", texture=default),
    )


def shading(m, info, stock, ink):
    """Select the physical response per material in mixed, instanced batches."""
    setp(m.mat, shading_model=u.MaterialShadingModel.MSM_FROM_MATERIAL_EXPRESSION)

    def model(value):
        return m.expr("ShadingModel", shading_model=value)

    threshold = m.expr("Constant", r=0.5)

    def choose(mask, off, on):
        # Shading models are discrete. Lerp requests numeric derivatives
        # for their IDs, which is invalid on both SM5 and SM6.
        select = m.expr("If")
        for label, src in zip(
            E.get_material_expression_input_names(select),
            (mask, threshold, on, off, off),
            strict=True,
        ):
            if not E.connect_material_expressions(src, "", select, str(label)):
                raise RuntimeError(f"Missing shading model input: {label}")
        return select

    foliage = m.function("Leaf", 1, "return 1.-step(.25,abs(Info.x-6.));", Info=info)
    lacquer = m.function(
        "Enamel", 1, "return (Info.x<.25 && Stock.x<.42) ? 1. : 0.;", Info=info, Stock=stock
    )
    lit = choose(
        lacquer,
        model(u.MaterialShadingModel.MSM_DEFAULT_LIT),
        model(u.MaterialShadingModel.MSM_CLEAR_COAT),
    )
    combined = choose(foliage, lit, model(u.MaterialShadingModel.MSM_TWO_SIDED_FOLIAGE))
    if not E.connect_material_property(combined, "", P.MP_SHADING_MODEL):
        raise RuntimeError("Missing material response")
    m.shader("SUBSURFACE_COLOR", 3, "return Ink.rgb*Ink.rgb*float3(.73,.88,.53);", Ink=ink)
    m.shader("CUSTOM_DATA0", 1, "return .31;", Info=info)
    m.shader("CUSTOM_DATA1", 1, "return max(.15,Stock.x*.74);", Stock=stock)


SHADE = (
    NOISE
    + """
int k=(int)(Info.x+.5);
float3 pigment=Ink.rgb*Ink.rgb;
float3 p=Local.xyz*.01;
float3 a=abs(Parameters.TangentToWorld[2].xyz);
float2 st=a.z>.64?p.xy:(a.x>a.y?p.yz:p.xz);
float2 foot=fwidth(st);
float small=saturate(1-length(foot)*32.);
float tiny=saturate(1-length(foot)*155.);
float stone=g.n(st*2.7)-.5;
// In the campus view, subpixel pores have already faded completely.
// Evaluate derivatives first so the branch cannot change the footprint.
float tooth=0.,powder=0.;
[branch] if(small>0.) tooth=(g.n(st*112.)-.5)*small;
[branch] if(tiny>0.) powder=(g.n(st*361.)-.5)*tiny;
float sparkle=1;
if(k==3 || k==14) {
    float2 v=st*float2(1,.071);
    float knot=g.n(v*3.1)+.33*g.n(v*10.);
    float heading=v.x*.3+v.y*.17+knot*.031;
    float stripe=g.band(heading*812.+g.n(v*21.)*2.4);
    float figure=g.grain(st);
    sparkle=1.+.39*(knot-.65)+.18*figure+.11*stripe+.21*tooth+.12*powder;
    pigment*=float3(1.,.965+.08*figure,.91+.11*figure);
    sparkle+=.56*Detail.b;
} else if(k==9) {
    float2 t=st*float2(11.,.43);
    float slice=g.n(t+stone*.36);
    float furrow=g.n(t*2.4+slice*1.6);
    sparkle=.53+.62*slice+.29*furrow+.19*g.band(st.x*134.+slice*11.)+.57*tooth;
} else if(k==2 || k==11 || k==13 || k==15) {
    float islands=g.n(st*.18)-.5;
    float wet=k==13?Wetness:0;
    float amount=k==11?.49:k==2?.115:.27;
    sparkle=1.+(islands+.5*stone+1.25*tooth+.74*powder)*amount;
    if(k==15)sparkle+=.058*g.band(st.y*13.+stone*2.8);
    [branch] if(k==2) {
        float cloud=g.n(st*.83+stone*.36);
        float vein=abs(cloud-.47);
        float blur=min(.18,length(foot)*.76);
        float thread=1.-smoothstep(.0,.017+blur,vein);
        sparkle+=.14*(cloud-.5)-.16*thread*.017/(.017+blur);
        [branch] if(length(foot)<.04)
            sparkle+=.73*g.chips(st*19.,length(foot)*19.)+.64*g.chips(st*54.,length(foot)*54.);
    }
    sparkle+=Detail.b*(k==2?.27:k==11?.94:.54);
    if(k==11) {
        float moss=smoothstep(.33,.73,g.n(st*1.73)+.16*g.n(st*37.));
        float litter=smoothstep(.61,.86,g.n(st*float2(41.,8.))+.11*stone);
        pigment*=lerp(float3(1.09,.92,.72),float3(.68,1.13,.91),moss);
        pigment=lerp(pigment,float3(.26,.143,.044),litter*.48);
    }
    if(k==13)sparkle*=1.-wet*(.13+.34*g.pool(p.xy));
    [branch] if(Info.y < -7.40) {
        // A continuous wet margin across faces previously separated into
        // whole material cells. Low water uncovers shale and salt grasses.
        float rise=Info.y+10.;
        float patch=g.n(st*.69+stone*.21);
        float drift=g.n(st*2.21);
        float above=rise+.22*(patch-.5)+.055*(drift-.5);
        float3 flat=lerp(float3(.063,.050,.034),float3(.209,.169,.103),smoothstep(.0,.57,above));
        float3 sward=lerp(float3(.078,.11,.041),float3(.154,.171,.070),patch);
        flat=lerp(flat,sward,smoothstep(.43,1.30,above+.57*(patch-.5)));
        pigment=lerp(flat,pigment,smoothstep(1.37,2.50,rise));
        sparkle*=.88+.20*drift+.08*patch;
    }
} else if(k==6) {
    float veins=g.band(177.*st.x+98.*st.y+3.1*g.n(st*8.));
    sparkle=.975+.15*stone+.12*tooth+.096*veins+.28*Detail.b;
    float canopy=g.n(p.xy*.34+p.z*.21);
    pigment*=lerp(float3(.64,.83,1.13),float3(1.25,1.15,.72),canopy);
} else if(k==5) {
    float warp=g.band(1380.*(st.x+st.y))*g.band(1510.*(st.x-st.y));
    sparkle=1.+.14*warp+.11*tooth+.22*powder;
} else if(k==10) {
    float2 q=st+float2(0.13,-0.23)*Time;
    float bank=g.n(st*.056+g.n(q*.137)*.4);
    float chop=g.n(q*float2(.68,1.41)+g.n(q*.22));
    pigment*=lerp(float3(.71,.91,1.05),float3(1.,1.16,1.17),bank);
    sparkle=.83+.24*chop+.14*bank;
} else {
    sparkle=1.+(k==8?.43:.068)*powder+.023*tooth+Detail.b*(k==8?.23:k==1?.092:.046);
}
return saturate(pigment*sparkle);
"""
)

BUMP = (
    NOISE
    + """
float3 N=normalize(Parameters.TangentToWorld[2].xyz);
float3 p=Pos.xyz*.01;
int k=(int)(Info.x+.5);
float2 t=(abs(N.z)>.64?p.xy:(abs(N.x)>abs(N.y)?p.yz:p.xz));
float near=saturate(1.-length(fwidth(t))*55.);
float micro=0.;
float2 r=0.;
if(k==10) {
    float footprint=length(fwidth(t));
    float2 w=t+float2(.12,-.14)*Time;
    float2 bend=float2(g.n(w*.24),g.n(w*.33+19.2))-.5;
    float2 broad=w*.54+1.6*bend;
    float2 q=float2(.82*t.x-.57*t.y,.57*t.x+.82*t.y)+bend*.8;
    float2 crossWind=float2(g.n(q*float2(1.7,4.7)+float2(.2,-.55)*Time),
                            g.n(q.yx*float2(2.3,1.5)+float2(.91,.27)*Time))-.5;
    // Superimpose long swell slopes and shorter oblique capillary waves.
    float swell=g.band(dot(t,float2(1.6,2.1))-Time*5.1+1.4*bend.x);
    float crest=g.band(dot(t,float2(-5.3,3.8))-Time*8.+bend.y*3.);
    r=float2(g.n(broad),g.n(broad*1.26+11.))*.12-.06;
    r+=float2(.61,.79)*.052*swell+float2(-.81,.58)*.039*crest;
    r+=crossWind*.14*(1.-smoothstep(.06,.68,footprint));
    float2 fine=float2(g.n(q*float2(4,17)+Time*.6),g.n(q*float2(7,22)-Time*.7))-.5;
    r+=fine*.155*(1.-smoothstep(.014,.126,footprint));
} else {
    [branch] if(near>0.) {
        if(k==3 || k==14 || k==9) {
            r=float2(g.n(t*float2(133,7))-.5,g.n(t*float2(74,5))-.5)*near*(k==9?.3:.06);
        } else {
            micro=k==2?.031:k==8?.12:k==5?.13:k==13?.08:k==15?.14:.01;
            r=(float2(g.n(t*135.),g.n(t*185.+13.))-.5)*near*micro;
        }
    }
    if(k==13) {
        float pool=g.pool(p.xy)*Wetness;
        // Stagger the impacts in world space. Keep the rings inside each cell.
        float2 cell=floor(t*2.3);
        float age=frac(Time*1.31+g.hash(cell));
        float2 delta=frac(t*2.3)-.5;
        float radial=length(delta);
        float ripple=g.band((radial-age*.39)*86.)*(1.-age)*smoothstep(.0,.06,age);
        ripple*=1.-smoothstep(.025,.11,abs(radial-age*.39));
        r=r*(1.-.94*pool)+delta/max(radial,.001)*ripple*pool*.051;
    }
}
float scale=k==9?.88:k==11?.75:k==3||k==14?.33:k==13||k==15?.49:
            k==0?.045:k==1?.078:k==6?.19:.22;
r+=Detail.rg*scale;
float3 A=normalize(cross(N,abs(N.z)<.94?float3(0,0,1):float3(0,1,0)));
return normalize(N+A*r.x+cross(N,A)*r.y);
"""
)
ROUGH = (
    NOISE
    + """
int k=(int)(Info.x+.5);
float r=Stock.x;
float2 st=Pos.xy*.01;
float2 d=fwidth(st);
float nearby=saturate(1.-length(d)*60.);
[branch] if(nearby>0.) r+=(g.n(st*122.)-.5)*.061*nearby;
if (k==13) {
    r=lerp(r,lerp(.32,.059,g.pool(st)),Wetness);
}
if(k==2 && r<.36) r=r*.68+.071*(g.n(st*2.1)-.5);
if(k==1) r*=.82;
if(k==8) r=max(.56,r);
r+=Detail.a*(k==1?.24:k==0?.115:k==13?.08:.36);
if(k==3 || k==14) {
    float3 a=abs(Parameters.TangentToWorld[2].xyz);
    float2 face=a.z>.64?st:(a.x>a.y?Pos.yz*.01:Pos.xz*.01);
    r+=.072*g.grain(face)-.067;
}
if(k==10)r=lerp(.102,.24,smoothstep(.04,.77,length(d)));
if(Info.y < -3.) r=lerp(.24,r,smoothstep(.02,.84,Info.y+10.));
return clamp(r,.052,.99);
"""
)


def coat(mask=False):
    m = Surface("Strata" if mask else "Finish", mask=mask)
    ink = m.expr("VertexColor")
    uv = m.expr("TextureCoordinate", coordinate_index=0)
    info = m.expr("TextureCoordinate", coordinate_index=1)
    pos = m.expr("WorldPosition")
    seconds = m.param("Seconds", 0)
    local = m.expr("LocalPosition")
    relief = detail(m, info, local)
    if not mask:
        E.set_base_material_usage(m.mat, u.MaterialUsage.MATUSAGE_NANITE)
        shading(m, info, uv, ink)
    glow = m.param("Light", 1)
    wet = m.param("Wet", 0.3)
    m.shader(
        "BASE_COLOR",
        3,
        SHADE,
        Ink=ink,
        Info=info,
        Local=local,
        Detail=relief,
        Wetness=wet,
        Time=seconds,
    )
    m.shader("ROUGHNESS", 1, ROUGH, Stock=uv, Info=info, Pos=local, Wetness=wet, Detail=relief)
    m.shader("NORMAL", 3, BUMP, Pos=local, Info=info, Time=seconds, Wetness=wet, Detail=relief)
    m.shader("METALLIC", 1, "return Stock.y;", Stock=uv)
    thread = {"Bead": m.param("Bead", 0)} if mask else {}
    hot = (
        """
        if (Info.x > 15.5)
            return float3(1.,.30,.041)*(.12+3.1*(1.-smoothstep(.0,.045,max(0.,Bead-Info.y))));
    """
        if mask
        else ""
    )
    m.shader(
        "EMISSIVE_COLOR",
        3,
        hot
        + """float3 pigment=Ink.rgb*Ink.rgb;
        // Surveyed landscape vertices store depth or elevation in UV1.y.
        float3 emission=pigment*(abs(Info.x-10.)<.3 ? 0. : max(Info.y,0.))*Lamp;
        // The recessed ceiling panels in the far towers and the windows of
        // the saloon have lower nominal output than white safety lanterns.
        if(abs(Info.x-7)<.3 && Info.y<.85) emission*=City;
        // Only the lanterns and glasshouse panes outside the timber studio
        // have a municipal dimmer. The warmer print stock stays ungraded.
        float outskirts=smoothstep(.94,1.12,max(abs(Pos.x)/4400.,abs(Pos.y)/3260.));
        float lamps=abs(Info.x-7)<.3 ? 2.45 : (abs(Info.x)<.3 ? 1.15 : 0.);
        emission*=1.+outskirts*Valley*lamps;
        if(abs(Info.x-6)<.3) emission+=pigment*.046*Lamp;
        return emission;""",
        Ink=ink,
        Info=info,
        Lamp=glow,
        Pos=pos,
        Valley=m.param("Valley", 0.0),
        City=m.param("Windows", 1.0),
        **thread,
    )
    if mask:
        cut = m.param("Layer", 1000)
        m.shader(
            "OPACITY_MASK",
            1,
            "return Info.x>15.5 ? step(Info.y,Bead) : step(Pos.z,Slice);",
            Pos=pos,
            Info=info,
            Slice=cut,
            **thread,
        )
    m.write()


def airframe():
    """Filter the deck probe by finish and keep fine paint relief in part space."""
    m = Surface("Airframe")
    ink = m.expr("VertexColor")
    stock = m.expr("TextureCoordinate", coordinate_index=0)
    info = m.expr("TextureCoordinate", coordinate_index=1)
    local = m.expr("LocalPosition")
    grain = m.function(
        "Paint stipple and turned metal",
        1,
        NOISE
        + """
        float2 st = Pos.xy + float2(.51,.83)*Pos.z;
        float metal = step(.7, Stock.y);
        float2 d = lerp(st*2.,st*float2(.33,6.),metal);
        float fade = 1.-smoothstep(.24,1.35,length(fwidth(d)));
        return fade*(g.n(d)-.5);
        """,
        Pos=local,
        Stock=stock,
    )
    m.shader("BASE_COLOR", 3, "return Ink.rgb*Ink.rgb*(1.+.052*Grain);", Ink=ink, Grain=grain)
    m.shader("METALLIC", 1, "return Stock.y;", Stock=stock)
    m.shader("SPECULAR", 1, "return .58;", Stock=stock)
    m.shader("ROUGHNESS", 1, "return clamp(Stock.x+.078*Grain,.064,.94);", Stock=stock, Grain=grain)
    probe = m.expr("TextureSampleParameterCube", parameter_name="ApronSky")
    if not E.connect_material_expressions(m.expr("ReflectionVectorWS"), "", probe, "UVs"):
        raise RuntimeError("Missing aircraft reflection coordinates")
    m.shader(
        "EMISSIVE_COLOR",
        3,
        """
        float3 tint=Ink.rgb*Ink.rgb;
        float3 N=normalize(Parameters.TangentToWorld[2].xyz);
        float edge=pow(1.-saturate(abs(dot(N,Look))),5.);
        float3 F0=lerp(float3(.045,.045,.045),tint,Stock.y);
        float3 F=lerp(F0,1.,edge);
        float glass=1.-smoothstep(.08,.13,Stock.x);
        float gloss=1.-smoothstep(.13,.36,Stock.x);
        float3 highlight=min(Sky.rgb,5.)*lerp(F,float3(.34,.40,.48)+edge*.35,glass);
        return tint*max(Info.y,0.)+highlight*gloss*Strength;
        """,
        Ink=ink,
        Info=info,
        Stock=stock,
        Look=m.expr("CameraVectorWS"),
        Sky=probe,
        Strength=m.param("ProbeWeight", 0),
    )
    m.write()


def glass():
    m = Surface("Glazing", glass=True)
    ink = m.expr("VertexColor")
    stock = m.expr("TextureCoordinate", coordinate_index=0)
    look = m.expr("CameraVectorWS")
    m.shader("BASE_COLOR", 3, "return Ink.rgb*Ink.rgb;", Ink=ink)
    m.shader("ROUGHNESS", 1, "return clamp(Stock.x,.066,.235);", Stock=stock)
    m.shader("METALLIC", 1, "return Stock.y*.55;", Stock=stock)
    m.shader(
        "OPACITY",
        1,
        """
        float facing=abs(dot(Look,Parameters.TangentToWorld[2].xyz));
        float fresnel=pow(1.-saturate(facing),5.);
        return lerp(.061,.64,fresnel);""",
        Look=look,
    )
    m.shader(
        "EMISSIVE_COLOR",
        3,
        """
        float3 r=reflect(-normalize(Look),normalize(Parameters.TangentToWorld[2].xyz));
        return saturate(r.z+.1)*Ink.rgb*.214;""",
        Ink=ink,
        Look=look,
    )
    m.write()


def display():
    m = Surface("Display", unlit=True)
    tex = m.expr(
        "TextureSampleParameter2D",
        parameter_name="Surface",
        texture=u.load_asset("/Engine/EngineResources/DefaultTexture.DefaultTexture"),
        sampler_type=u.MaterialSamplerType.SAMPLERTYPE_COLOR,
    )
    m.shader(
        "EMISSIVE_COLOR",
        3,
        """
        // A monitor's 5–12% dark theme sits on the toe of the cinematic
        // contrast curve. Compensate only those shadows, tapering to zero
        // for markers and text, without lifting the scenery or pure black.
        float3 v=max(0.,Screen.rgb);
        float3 lift=.0245*(1.-exp2(-174.*v))*exp2(-7.8*v);
        return (v+lift*Office)*Intensity;
        """,
        Screen=tex,
        Office=m.param("Office", 0.0),
        Intensity=m.param("Brightness", 2),
    )
    m.write()


# The plate is the current three-dimensional inspection scene, rendered
# orthogonally to the paper or screen by a component owned by the exhibit.
ILLUSTRATION = """
// Material coordinates are carried by the moving web. The dry region trails
// the print line, and only the active swath follows the reversing carriage.
float2 uv=UV;
float2 footprint=max(fwidth(uv)*.55,float2(.00003,.00003));
float3 cotton=float3(.926,.906,.848);
float deposited=1.;
if(abs(Swath)>.00001) {
    float rowDistance=1.-uv.y;
    float prior=smoothstep(rowDistance-footprint.y,rowDistance+footprint.y,Reveal);
    float nextBand=smoothstep(rowDistance-footprint.y,rowDistance+footprint.y,Reveal+abs(Swath));
    float column=Swath>0.?uv.x:1.-uv.x;
    float reach=smoothstep(column-footprint.x,column+footprint.x,Sweep);
    deposited=lerp(prior,nextBand,reach);
}
// Positive aspect selects verified sRGB artwork. No model title, artwork
// treatment, badges or crop are applied to a submitted image. An unassigned
// mount is clean stock while a live edition occupies the press or gallery.
if(ImageAspect<0.) return cotton;
[branch] if(ImageAspect>0.) {
    float2 dimensions=float2(Aspect,1.);
    float2 source=float2(ImageAspect,1.);
    float border=PaperBase>.5?.022:.012;
    float2 limit=(dimensions-2.*border)/source;
    float2 size=source*min(limit.x,limit.y);
    float2 local=(uv-.5)*dimensions;
    float2 photo=local/size+.5;
    float2 aa=footprint*dimensions;
    float2 edge=1.-smoothstep(.5*size-aa,.5*size+aa,abs(local));
    float3 color=Texture2DSample(Plate,PlateSampler,photo).rgb;
    float3 ground=lerp(float3(.018,.021,.027),cotton,PaperBase);
    return lerp(ground,color,edge.x*edge.y*deposited);
}
struct Letterpress {
    float inkSegment(float2 p, float2 a, float2 b) {
        float2 h = b-a;
        return length((p-a)-h*saturate(dot(p-a,h)/dot(h,h)));
    }
    float mark(float2 p) {
        // A four-letter run, drawn in ink coordinates on the current plate.
        p.x += .19*(p.y-.5);
        float d = min(inkSegment(p,float2(.038,.92),float2(.37,.08)),inkSegment(p,float2(.37,.08),float2(.70,.92)));
        d = min(d,inkSegment(p,float2(.18,.625),float2(.55,.625)));
        p.x -= .87;
        d = min(d,inkSegment(p,float2(0.,.92),float2(0.,.08)));
        d = min(d,inkSegment(p,float2(0.,.08),float2(.40,.08)));
        d = min(d,inkSegment(p,float2(0.,.56),float2(.40,.56)));
        d = min(d,abs(length(float2(max(0.,p.x-.40),p.y-.32))-.24) + max(0.,.40-p.x));
        p.x -= .87;
        d = min(d,inkSegment(p,float2(0.,.92),float2(0.,.08)));
        d = min(d,inkSegment(p,float2(0.,.08),float2(.55,.08)));
        d = min(d,inkSegment(p,float2(0.,.5),float2(.47,.5)));
        d = min(d,inkSegment(p,float2(0.,.92),float2(.55,.92)));
        p.x -= .79;
        d = min(d,inkSegment(p,float2(0.,.08),float2(.66,.92)));
        d = min(d,inkSegment(p,float2(.66,.08),float2(0.,.92)));
        float aa=clamp(.6*length(fwidth(p)),.002,.145);
        return 1.-smoothstep(.090-aa,.090+aa,d);
    }
};
Letterpress press;
float2 px=float2(.00067,.0012);
float technical=1.-step(.5,Edition);
float scale=Edition>=4.?.93:(Edition>.5?.98:1.);
float centerV=Edition>=4.?.56:.5;
float2 sheet = (uv-float2(.5,centerV))*float2(1.,(16./9.)/max(Aspect,.1))/scale+.5;
float4 sample0=Texture2DSample(Plate,PlateSampler,sheet);
float depth=sample0.a;
float3 radiance=sample0.rgb;
float coverage=1.-step(1520.,depth);
float D=abs(Texture2DSample(Plate,PlateSampler,sheet+float2(px.x,0.)).a-depth);
D+=abs(Texture2DSample(Plate,PlateSampler,sheet+float2(0.,px.y)).a-depth);
D+=abs(Texture2DSample(Plate,PlateSampler,sheet-float2(px.x,0.)).a-depth);
D+=abs(Texture2DSample(Plate,PlateSampler,sheet-float2(0.,px.y)).a-depth);
float grad=length(fwidth(radiance));
float edges=saturate(smoothstep(1.9,6.0,D)+grad*2.);
float2 ij=float2(uv.x*1.7778,uv.y);
float2 from=ij-float2(.90,.73);
float guideline=smoothstep(.0018,0.,abs(uv.y-.776));
float2 grid=abs(frac(ij*24.-.5)-.5)/max(fwidth(ij*24.),.018);
float contour=(1.-saturate(min(grid.x,grid.y)))*saturate(2.-length(fwidth(ij*24.)));
float3 graphite=float3(.017,.022,.031)+.019*contour+.025*(1.-uv.y);
float3 cad=graphite+float3(.093,.134,.173)*coverage;
cad+=edges*float3(.65,.78,.81);
cad+=float3(.24,.09,.024)*guideline;
float3 art=pow(max(0.,radiance*.84),.94);
float3 curve=saturate((art*(2.12*art+.041))/(art*(2.14*art+.66)+.165));
[branch] if(Edition<-.5) {
    // At a desk the object rests on a charcoal working grid. The depth
    // buffer keeps the viewport separate from the room and selectively
    // picks out creases, without applying the exhibition poster's grade.
    float3 ink=lerp(float3(.014,.019,.027),float3(.042,.056,.075),1.-uv.y);
    ink+=.019*contour;
    float2 coarse=abs(frac(ij*6.-.5)-.5)/max(fwidth(ij*6.),.012);
    ink+=.028*(1.-saturate(min(coarse.x,coarse.y)));
    float3 surface=curve*.86+float3(.025,.034,.045);
    float3 frame=lerp(ink,surface,coverage);
    frame=lerp(frame,float3(.62,.75,.84),.32*edges);
    return frame;
}
curve *= float3(1.,.80,.76);
float tone=saturate(1.-length(from*float2(.7,.95)));
float3 stage=lerp(float3(.062,.025,.021),float3(.61,.156,.085),tone);
float stripe=uv.x+.27*uv.y;
float tilt=uv.y+.31*(uv.x-.5);
stage*=1.-.4*smoothstep(.72,.726,tilt);
stage+=float3(.40,.195,.093)*(1.-smoothstep(.002,.006,abs(tilt-.76)));
if(Edition==2.) {
    stage=lerp(float3(.49,.37,.22),float3(1.,.89,.71),tone);
    stage=lerp(stage,float3(.118,.228,.241),smoothstep(.29,.30,stripe)*smoothstep(.65,.63,stripe));
}
if(Edition==3.) {
    stage=lerp(float3(.03,.07,.094),float3(.05,.17,.19),tone);
    stage+=.014*contour;
    stage+=float3(.78,.28,.086)*(1.-smoothstep(.024,.03,abs(tilt-.67)));
}
if(Edition>=4.) {
    // Indigo, vermilion and uncoated stock. Keep typography square on
    // different paper sizes and omit the car's title on user submissions.
    stage=lerp(float3(.009,.027,.049),float3(.027,.122,.177),tone);
    float disc=length((uv-float2(.767,.32))*float2(Aspect,1.));
    float slit=abs(frac(uv.y*41.)-.5);
    float etching=smoothstep(.24,.4,uv.y)*(1.-smoothstep(.26,.39,slit));
    float sun=(1.-smoothstep(.183,.188,disc))*(1.-etching);
    stage=lerp(stage,float3(.947,.509,.143),sun);
    float diagonal=uv.y+.478*(uv.x-.45);
    stage=lerp(stage,float3(.87,.158,.044),smoothstep(.689,.692,diagonal)*smoothstep(.763,.76,diagonal));
    stage+=float3(.65,.38,.187)*(1.-smoothstep(.001,.004,abs(diagonal-.781)));
    float word=press.mark((uv-float2(.086,.112))*float2(Aspect,1.)/.129);
    stage=lerp(stage,float3(.925,.848,.68),word*Original);
}
float3 output=lerp(stage,curve,coverage);
output=lerp(output,cad,technical);
float top=step(uv.y,.044);
float bar=step(.949,uv.y);
float3 mark=lerp(float3(.98,.93,.8),float3(.092,.10,.118),technical);
float margin=step(uv.x,.017)+step(.983,uv.x);
output=lerp(output,mark,saturate(top+bar+margin));
float row=step(.963,uv.y)*step(uv.y,.986)*step(.729,uv.x)*step(uv.x,.965);
output=lerp(output,lerp(float3(.085,.12,.13),float3(.91,.21,.023),step(.893,uv.x)),row);
float ticks=step(.042,uv.x)*step(uv.x,.341)*step(.961,uv.y)*step(uv.y,.982);
output=lerp(output,float3(.21,.22,.225),ticks*step(.74,frac(uv.x*64.)));
float badge=step(.032,uv.x)*step(uv.x,.106)*step(.011,uv.y)*step(uv.y,.034);
output=lerp(output,float3(1.,.21,.027),badge);
return lerp(cotton,output,deposited);
"""


def publication(lit):
    m = Surface("Pigment" if lit else "Viewport", unlit=not lit)
    tex = m.expr(
        "TextureObjectParameter",
        parameter_name="Plate",
        texture=u.load_asset("/Engine/EngineResources/DefaultTexture.DefaultTexture"),
        sampler_type=u.MaterialSamplerType.SAMPLERTYPE_COLOR,
    )
    uv = m.expr("TextureCoordinate", coordinate_index=0)
    swath = m.param("Swath", 0.0)
    reveal = m.param("Reveal", 1.0)
    plate = m.shader(
        "BASE_COLOR" if lit else "EMISSIVE_COLOR",
        3,
        ILLUSTRATION,
        Plate=tex,
        UV=uv,
        Edition=m.param("Edition", 0),
        Aspect=m.param("Aspect", 16.0 / 9.0),
        Original=m.param("Original", 1.0),
        ImageAspect=m.param("ImageAspect", 0.0),
        PaperBase=m.param("PaperBase", float(lit)),
        Reveal=reveal,
        Swath=swath,
        Sweep=m.param("Sweep", 1.0),
    )
    if lit:
        m.shader("EMISSIVE_COLOR", 3, "return Artwork*.107;", Artwork=plate)
        m.shader(
            "ROUGHNESS",
            1,
            """
            // A satin coating catches the task light. Recently inked paper
            // stays a little glossier for two passes behind the nozzle bank.
            float2 tooth=UV*float2(1800.,1260.);
            float fade=saturate(1.-length(fwidth(tooth)));
            float grain=frac(52.982*frac(dot(floor(tooth),float2(.06711,.00584))));
            float wet=step(.0001,abs(Swath))*(1.-smoothstep(0.,2.2*abs(Swath)+.0001,abs(1.-UV.y-Reveal)));
            float density=1.-saturate(dot(Artwork,float3(.2126,.7152,.0722)));
            return .46+fade*.08*(grain-.5)-density*(.105+.094*wet);
            """,
            Artwork=plate,
            UV=uv,
            Reveal=reveal,
            Swath=swath,
        )
    m.write()


# Crest height and slope use the same metre-space dispersive modes as the
# buoyancy probes. The local solver supplies additional displacement and foam.
RIVER = """
struct SurfaceWaves {
    float3 sample(float3 wave, float2 p, float seconds) {
        float phase = dot(wave.xy,p) - sqrt(9.81*length(wave.xy))*seconds;
        return wave.z * float3(sin(phase), cos(phase)*wave.xy);
    }
};
SurfaceWaves ocean;
float2 p=Pos.xy*.01;
float3 swell=ocean.sample(SwellA,p,Time)+ocean.sample(SwellB,p,Time)
             +ocean.sample(SwellC,p,Time)+ocean.sample(SwellD,p,Time);
float2 uv=(p-Grid.xy)*Grid.z;
float4 wake=0.;
[branch] if (Grid.z>0. && all(uv>0.) && all(uv<1.)) {
    wake=Texture2DSampleLevel(Field,FieldSampler,uv,0);
}
float depth=Info.y-8.;
return float4((swell+wake.xyz)*smoothstep(-.05,.74,depth),wake.w);
"""

RIPPLES = (
    NOISE
    + """
float2 p=Pos.xy*.01;
float2 q=float2(.87*p.x+.49*p.y,-.49*p.x+.87*p.y);
float footprint=length(fwidth(q));
float2 drift=q+float2(-.34,.19)*Time;
float2 bend=float2(g.n(drift*.81),g.n(drift*.68+21.))-.5;
float2 warped=drift+.46*bend;
float2 capillary=float2(g.n(warped*float2(17.,8.)-Time*.63),
                        g.n(warped.yx*float2(22.,9.)+Time*.89))-.5;
float2 wind=float2(g.n(warped*float2(4.,1.7)),g.n(warped.yx*float2(7.,2.)+18.))-.5;
float2 slope=Flow.yz+.055*bend+.163*wind*(1.-smoothstep(.032,.42,footprint));
slope+=capillary*(.09+.39*Flow.w)*(1.-smoothstep(.01,.12,footprint));
return normalize(float3(-slope,1.));
"""
)

FOAM = (
    NOISE
    + """
float2 p=Pos.xy*.01;
float2 q=p+float2(-.23,.16)*Time;
float a=g.n(2.4*q+Flow.yz*2.7);
float b=g.n(8.7*p+a*2.+Time*.38);
float pores=g.n(35.*q+b*2.);
float lace=.39*a+.36*b+.25*pores;
float shore=1.-smoothstep(.02,.23,abs(Info.y-8.-Flow.x-.06));
float bubbles=max(Flow.w,shore*smoothstep(.34,.8,a)*.57);
float rim=smoothstep(.27,.53,lace)*(1.-smoothstep(.54,.65,lace));
return saturate(bubbles*(.16+.42*lace+.59*rim)+.41*smoothstep(.34,.77,lace)*sqrt(bubbles));
"""
)


def river():
    m = Surface("River")
    setp(m.mat, shading_model=u.MaterialShadingModel.MSM_SINGLE_LAYER_WATER, two_sided=False)
    volume = m.expr("SingleLayerWaterMaterialOutput")
    # UE specifies optical coefficients per centimetre.
    for name, value in zip(
        E.get_material_expression_input_names(volume),
        ((0.00038, 0.00144, 0.00198), (0.0094, 0.0031, 0.0021), 0.23, (1.0, 1.0, 1.0)),
        strict=True,
    ):
        node = (
            m.expr("Constant3Vector", constant=u.LinearColor(*value, 1))
            if isinstance(value, tuple)
            else m.expr("Constant", r=value)
        )
        if not E.connect_material_expressions(node, "", volume, str(name)):
            raise RuntimeError(f"Unconnected water input {name}")
    pos = m.expr(
        "WorldPosition",
        world_position_shader_offset=u.WorldPositionIncludedOffsets.WPT_EXCLUDE_ALL_SHADER_OFFSETS,
    )
    info = m.expr("TextureCoordinate", coordinate_index=1)
    seconds = m.param("Seconds", 0)
    black = u.load_asset("/Engine/EngineResources/Black.Black")
    sampler = u.MaterialSamplerType
    field = m.expr(
        "TextureObjectParameter",
        parameter_name="Field",
        texture=black,
        sampler_type=sampler.SAMPLERTYPE_COLOR
        if black.get_editor_property("srgb")
        else sampler.SAMPLERTYPE_LINEAR_COLOR,
    )
    params = {
        name: m.expr(
            "VectorParameter", parameter_name=name, default_value=u.LinearColor(0, 0, 0, 1)
        )
        for name in ("Grid", "SwellA", "SwellB", "SwellC", "SwellD")
    }
    flow = m.function(
        "Height, slope and entrained air",
        4,
        RIVER,
        Pos=pos,
        Info=info,
        Time=seconds,
        Field=field,
        **params,
    )
    foam = m.function("Breaking foam", 1, FOAM, Pos=pos, Info=info, Time=seconds, Flow=flow)
    m.shader("WORLD_POSITION_OFFSET", 3, "return float3(0.,0.,100.*Flow.x);", Flow=flow)
    m.shader("NORMAL", 3, RIPPLES, Pos=pos, Time=seconds, Flow=flow)
    m.shader(
        "BASE_COLOR",
        3,
        """
        float depth=smoothstep(.22,3.8,Info.y-8.-Flow.x);
        float3 water=lerp(float3(.078,.223,.172),float3(.009,.058,.081),depth);
        return lerp(water,float3(.76,.88,.90),Air);""",
        Info=info,
        Flow=flow,
        Air=foam,
    )
    m.shader("OPACITY", 1, "return .074+.89*Air;", Air=foam)
    m.shader(
        "ROUGHNESS",
        1,
        "return .077+.054*saturate(length(Flow.yz)*3.)+.49*Air;",
        Flow=flow,
        Air=foam,
    )
    m.shader("SPECULAR", 1, "return .255+.14*Air;", Air=foam)
    m.write()


def vapor():
    m = Surface("Vapor", unlit=True)
    setp(m.mat, blend_mode=u.BlendMode.BLEND_ADDITIVE)
    color = m.expr("VertexColor")
    m.shader("EMISSIVE_COLOR", 3, "return Tint.rgb*2.7;", Tint=color)
    if not E.connect_material_property(color, "A", P.MP_OPACITY):
        raise RuntimeError("Missing aircraft vapor opacity")
    m.write()


command = u.SystemLibrary.get_command_line()
flight_only = u.SystemLibrary.parse_param(command, "FlightOnly")
if flight_only or not (
    u.SystemLibrary.parse_param(command, "PrintOnly")
    or u.SystemLibrary.parse_param(command, "AirframeOnly")
):
    vapor()
if not flight_only and not u.SystemLibrary.parse_param(command, "PrintOnly"):
    airframe()
if not flight_only and not u.SystemLibrary.parse_param(command, "AirframeOnly"):
    if not u.SystemLibrary.parse_param(command, "PrintOnly"):
        river()
        coat()
        coat(True)
        glass()
        display()
    publication(False)
    publication(True)
