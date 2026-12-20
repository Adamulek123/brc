-- Independently inspect the displayed corners on each step.
local storage=game.ReplicatedStorage
local function run(name,on)
    local h=require(storage[name.."Probe"])("new",{live=true,edgeCollision=on,collisions=on,animatedPins=on})
    local r={gap=math.huge,error=0,travel=0,checks=0}
    local points,ramp={},{}
    local first
    if name=="Sail" then first=h("joint","Carrier/Support") end
    for _,part in h("model"):GetChildren() do
        local m=part.MeshContent.Object
        for _,id in m:GetVertices() do
            local x=m:GetPosition(id)
            local target=part.Name=="Trough" and ramp or points
            if name~="Cross" or x.Y>0 then table.insert(target,{m,id,x}) end
        end
    end
    local left=math.huge
    for _,p in points do left=math.min(left,p[3].X) end
    local function pos(p) return p[1]:GetPosition(p[2]) end
    for _=1,72 do
        h("step",1/60)
        if name=="Sail" then
            local joint=h("joint","Carrier/Support")
            r.travel=math.max(r.travel,(first.Position-joint.Position).Magnitude)
            for _,p in points do
                if math.abs(p[3].X-left)<.001 then
                    local expected=joint*first:PointToObjectSpace(p[3])
                    r.error=math.max(r.error,(expected-pos(p)).Magnitude)
                    r.checks+=1
                end
            end
        elseif name=="Cross" then
            -- The fixed strip spans |z| <= .146 studs. Intersect both long
            -- edges with its centerline independently of the solver.
            local checked=0
            for _,p in points do
                for _,q in points do
                    if p[3].Z<0 and q[3].Z>0 and p[3].X==q[3].X then
                        local a,b=pos(p),pos(q)
                        assert(a.Z<0 and b.Z>0)
                        local x=a:Lerp(b,-a.Z/(b.Z-a.Z))
                        assert(math.abs(x.X)<1.82)
                        r.gap=math.min(r.gap,x.Y+p[3].Y)
                        checked+=1
                    end
                end
            end
            assert(checked==2)
            r.checks+=checked
        else
            local cols={}
            for _,p in ramp do table.insert(cols,pos(p)) end
            table.sort(cols,function(a,b) return a.X<b.X end)
            r.travel=math.max(r.travel,(pos(ramp[1])-ramp[1][3]).Magnitude)
            for _,p in points do
                local x=pos(p)
                for j=2,#cols do
                    local a,b=cols[j-1],cols[j]
                    if b.X>a.X and a.X<=x.X and b.X>=x.X then
                        local y=a.Y+(b.Y-a.Y)*(x.X-a.X)/(b.X-a.X)
                        r.gap=math.min(r.gap,x.Y-y)
                        r.checks+=1
                        break
                    end
                end
            end
        end
    end
    r.stats=h("stats")
    h("clear")
    if name=="Sail" then r.gap=nil end
    return r
end
local all={}
for _,name in {"Cross","Trough","Sail"} do
    all[name]=run(name,true)
    all[name.."Off"]=run(name,false)
end
local json=game.HttpService:JSONEncode(all)
assert(all.Cross.gap>.02 and all.Cross.stats.edgeContacts>0 and all.CrossOff.gap<-.2,json)
assert(all.Trough.checks>10000 and all.Trough.gap>0 and all.Trough.travel>.5 and all.Trough.stats.meshContacts>0 and all.TroughOff.gap<-.2,json)
assert(all.Sail.checks>=1080 and all.Sail.travel>.5 and all.Sail.error<.001 and all.SailOff.error>.5,json)
return json
