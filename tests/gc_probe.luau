-- Wait for weak values to expire without relying on a particular heap size.
return function()
    local probe = setmetatable({}, {__mode="v"})
    for _=1,3 do
        probe[1]={}
        for _=1,16384 do
            buffer.create(2048)
            if not probe[1] then break end
        end
        assert(not probe[1],"GC did not run")
    end
end
