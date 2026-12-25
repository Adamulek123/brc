-- Disposable contact probe in a managed Edit session. Inspect the rendered
-- vertices and triangles independently of the solver's contact counters.
local storage=game:GetService("ReplicatedStorage")
local results={}
local function bounds(mesh)
    local lo,hi=Vector3.one*1e6,-Vector3.one*1e6
    for _,id in mesh:GetVertices() do
        local x=mesh:GetPosition(id)
        lo=lo:Min(x)
        hi=hi:Max(x)
    end
    return lo,hi
end

local function fold(enabled)
    local h=require(storage.FoldProbe)("new",{live=true,selfCollision=enabled})
    local pieces=h("model"):GetChildren()
    local upper=pieces[2].MeshContent.Object
    local low,hi=bounds(pieces[1].MeshContent.Object)
    -- The fixed lower rows extend to the last row before the hinge.
    local limit=low.X+2.7*3.65/2.88
    local gap,count=math.huge,0
    for step=1,72 do
        h("step",1/60)
        local checked=0
        for _,id in upper:GetVertices() do
            local x=upper:GetPosition(id)
            if x.X<limit and x.X>low.X and x.Z>low.Z and x.Z<hi.Z then
                gap=math.min(gap,x.Y-low.Y)
                checked+=1
            end
        end
        assert(checked>=50,"No panel overlap")
        count+=checked
    end
    local s=h("stats")
    h("clear")
    assert(s.pinDrift<1e-5 and s.steps==72)
    s.gap,s.checked=gap,count
    return s
end

local function moving(name,enabled)
    local h=require(storage[name.."Probe"])("new",{live=true,collisions=enabled})
    local model=h("model")
    local box=name=="Box"
    local obstacle=model[box and "Paddle" or "Roller"]
    local lo,hi=bounds(obstacle.MeshContent.Object)
    local center,half=(hi+lo)/2,(hi-lo)/2
    local initial=obstacle.CFrame*center
    local depth=0
    local checks=0
    local cloth={}
    for _,part in model:GetChildren() do
        if part==obstacle then continue end
        local m=part.MeshContent.Object
        local faces={}
        for _,face in m:GetFaces() do table.insert(faces,m:GetFaceVertices(face)) end
        table.insert(cloth,{mesh=m,faces=faces,ids=m:GetVertices(),points={}})
    end
    local function inspect(v)
        local d=v-center
        local gap=half-d:Abs()
        depth=math.max(depth,box and math.min(gap.X,gap.Y,gap.Z) or half.X-d.Magnitude)
        checks+=1
    end
    local cpu=0
    for step=1,72 do
        local before=os.clock()
        h("step",1/60)
        cpu+=os.clock()-before
        if not enabled then continue end
        for _,piece in cloth do
            local v=piece.points
            for _,id in piece.ids do
                v[id]=obstacle.CFrame:PointToObjectSpace(piece.mesh:GetPosition(id))
                inspect(v[id])
            end
            for _,f in piece.faces do
                local a,b,c=v[f[1]],v[f[2]],v[f[3]]
                inspect((a+b)*.5)
                inspect((a+c)*.5)
                inspect((b+c)*.5)
                inspect((a+b+c)/3)
            end
        end
    end
    local s=h("stats")
    if checks>0 then s.meshDepth=depth end
    s.checked,s.stepMs=checks,cpu*1000/72
    s.travel=(obstacle.CFrame*center-initial).Magnitude
    h("clear")
    return s
end

results.fold=fold(nil)
results.noSelf=fold(false)
for _,shape in {"Sphere","Box"} do
    local a,b=moving(shape,true),moving(shape,false)
    results[shape]=a
    results[shape.."Control"]=b
end
-- A world-space gameplay primitive follows an externally controlled CFrame.
local pivot=CFrame.new(7,3,-4)*CFrame.Angles(0,.8,0)
local h=require(storage.SphereProbe)("new",{live=true,collisions=false,pivot=pivot})
for i=1,60 do
    h("obstacles",{{frame=pivot*CFrame.new(0,i/60-.6,0),radius=.7}})
    h("step",1/60)
end
results.external=h("stats")
h("obstacles",{})
h("clear")
local json=game.HttpService:JSONEncode(results)
assert(results.fold.gap>.05 and results.fold.selfContacts>0 and results.noSelf.gap<-.5,json)
for _,name in {"Sphere","Box"} do
    local a,b=results[name],results[name.."Control"]
    assert(a.meshDepth<1e-4 and a.checked>100000 and a.travel>1 and a.contacts>0 and a.faceContacts>0 and
        a.pinDrift<1e-5 and a.meanY>b.meanY+.5 and b.contacts==0,json)
end
assert(results.external.contacts>0 and results.external.penetration<1e-4,json)
return json
