-- From the checkout root: lune run scripts/test_edge_groups.luau
local fs=require("@lune/fs")
local luau=require("@lune/luau")
local V=require("@lune/roblox").Vector3
local src=fs.readFile("studio/SurfaceContacts.luau")
-- Count swept-box tests before edgePair can discard a foreign group.
local code,n=src:gsub("local function test%(e,f%)",[[%0
        if e[1].group==f[1].group then
            table.insert(sim.order,e.id*100+f.id)
        else
            sim.foreign+=1
        end]])
assert(n==1)
local solve=luau.load("local Vector3=...\n"..code.."\nreturn edgeContacts")(V)

local function check(names,contiguous)
    local sim={edges={},edgeGrid={},buckets={},long={},cell=1}
    local groups={}
    for i,name in names do
        local group=groups[name] or {distance=0.125}
        groups[name]=group
        sim.edges[i]={id=i,{group=group,near={},pin=0},{group=group,near={},pin=0}}
    end
    -- Every sweep contains the origin. Reverse endpoints so even Lune's
    -- two-argument Min/Max cover the whole edge. Reuse across changing poses.
    for _,mode in {"mixed","long","short","mixed"} do
        sim.order,sim.foreign,sim.edgeContacts={},0,0
        local expected,long={},{}
        for i,e in sim.edges do
            local large=mode=="long" or (mode=="mixed" and i%2==0)
            local d=if i%3==0 then V.zAxis elseif i%3==1 then V.xAxis else V.yAxis
            d*=if large then 10 else 0.5
            e[1].x,e[1].old,e[2].x,e[2].old=-d,d,d,-d
            -- Oversized edges scan all predecessors. Short ones see long
            -- predecessors first, then the rest in bucket insertion order.
            local short={}
            for j=1,i-1 do
                if names[j]==names[i] then
                    table.insert(if large or long[j] then expected else short,i*100+j)
                end
            end
            for _,pair in short do table.insert(expected,pair) end
            long[i]=large
        end
        solve(sim)
        assert(#sim.order==#expected)
        for i,pair in expected do assert(sim.order[i]==pair) end
        if contiguous then assert(sim.foreign==0) end
        local count=0
        for i,large in long do
            if large then
                count+=1
                assert(sim.long[count]==sim.edges[i])
            end
        end
        assert(#sim.long==count)
        if #names>0 then assert(sim.edgeContacts>0) end
    end
end

check({},true)
check({1,1,1,1},true)
check({1,1,1,1,2,2,2,3,3,3,3},true)
check({1,1,2,2,3,3,1,1,2,2},false)
print("Edge contact groups passed")
