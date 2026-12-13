-- Run only inside the generated local Benchmark place in Edit mode.
local AssetService = game:GetService("AssetService")
local HttpService = game:GetService("HttpService")
local Lighting = game:GetService("Lighting")
local active
return function(key)
    local source = assert(script:FindFirstChild(key), "Frame not in this run")
    local chunks = {source.Value}
    for i = 1, #source:GetChildren() do
        chunks[i+1] = source[tostring(i)].Value
    end
    local packet = HttpService:JSONDecode(table.concat(chunks))
    local mesh = assert(AssetService:CreateEditableMesh(), "EditableMesh unavailable")
    local vertices = {}
    local colors = {}
    for i, v in ipairs(packet.vertices) do
        vertices[i] = mesh:AddVertex(Vector3.new(unpack(v)))
    end
    for _, face in ipairs(packet.faces) do
        local f = face.ids
        local id = mesh:AddTriangle(vertices[f[1]+1], vertices[f[2]+1], vertices[f[3]+1])
        local k = table.concat(face.rgb, ",")
        local color = colors[k] or mesh:AddColor(Color3.fromRGB(unpack(face.rgb)), 1)
        colors[k] = color
        mesh:SetFaceColors(id,{color,color,color})
        if face.uv then
            local uv = {}
            for i, p in ipairs(face.uv) do
                uv[i] = mesh:AddUV(Vector2.new(p[1],p[2]))
            end
            mesh:SetFaceUVs(id,uv)
        end
    end
    local part = AssetService:CreateMeshPartAsync(Content.fromObject(mesh))
    part.Name = "Sample"
    part.Anchored = true
    part.CanCollide = false
    part.DoubleSided = true
    part.Color = Color3.new(1,1,1)
    part.Material = Enum.Material.SmoothPlastic
    -- EditableMesh positions already include the object offset.
    part.CFrame = CFrame.identity
    local image
    if packet.texture then
        local tex = packet.texture
        local size = Vector2.new(tex.width,tex.height)
        image = assert(AssetService:CreateEditableImage({Size=size}), "EditableImage unavailable")
        local rgba = game:GetService("EncodingService"):Base64Decode(buffer.fromstring(tex.rgba))
        image:WritePixelsBuffer(Vector2.zero,size,rgba)
        part.TextureContent = Content.fromObject(image)
    end
    if active then
        active.part:Destroy()
        active.mesh:Destroy()
        if active.image then active.image:Destroy() end
    end
    active = {part=part,mesh=mesh,image=image}
    Lighting.Brightness = 0
    Lighting.Ambient = Color3.new(1,1,1)
    Lighting.OutdoorAmbient = Lighting.Ambient
    Lighting.EnvironmentDiffuseScale = 0
    Lighting.EnvironmentSpecularScale = 0
    Lighting.GlobalShadows = false
    local bg = workspace:FindFirstChild("Backdrop") or Instance.new("Part")
    bg.Name = "Backdrop"
    bg.Anchored = true
    bg.Size = Vector3.new(200,100,1)
    bg.Position = Vector3.new(0,0,-12)
    bg.Color = Color3.new(0,0,0)
    bg.Parent = workspace
    part.Parent = workspace
    local camera = workspace.CurrentCamera
    camera.CameraType = Enum.CameraType.Scriptable
    camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
    camera.FieldOfView = packet.fov
    camera.CFrame = CFrame.new(0,0,packet.distance)
    camera.Focus = CFrame.identity
    return key
end
