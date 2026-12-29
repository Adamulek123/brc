-- Session-scoped native MeshPart from the exact GLB vertex and triangle arrays.
local Assets = game:GetService("AssetService")
local Encoding = game:GetService("EncodingService")

return function(folder, fidelity, resources)
	local chunks = {}
	for i=1,#folder:GetChildren() do chunks[i]=folder[tostring(i)].Value end
	local data=Encoding:Base64Decode(buffer.fromstring(table.concat(chunks)))
	local vertices=buffer.readu32(data,0)
	local triangles=buffer.readu32(data,4)
	-- Match the compiler's GLB basis (src/scene/direct.rs) before fitting the bounds.
	local basis=CFrame.Angles(math.rad(-72),0,math.rad(-28))*CFrame.Angles(math.pi/2,0,0)
	local function vector(p)
		return basis:VectorToWorldSpace(Vector3.new(buffer.readf32(data,p),buffer.readf32(data,p+4),buffer.readf32(data,p+8)))
	end
	local mesh=assert(Assets:CreateEditableMesh())
	table.insert(resources,mesh)
	local ids,normals,uvs={},{},{}
	local p=40
	for i=0,vertices-1 do
		ids[i]=mesh:AddVertex(vector(p))
		normals[i]=mesh:AddNormal(vector(p+12))
		uvs[i]=mesh:AddUV(Vector2.new(buffer.readf32(data,p+24),buffer.readf32(data,p+28)))
		p+=32
	end
	for i=1,triangles do
		local a,b,c=buffer.readu16(data,p),buffer.readu16(data,p+2),buffer.readu16(data,p+4)
		local face=mesh:AddTriangle(ids[a],ids[b],ids[c])
		mesh:SetFaceNormals(face,{normals[a],normals[b],normals[c]})
		mesh:SetFaceUVs(face,{uvs[a],uvs[b],uvs[c]})
		p+=6
	end
	assert(#mesh:GetFaces()==triangles)
	local status,content=Assets:CreateDataModelContentAsync(Content.fromObject(mesh))
	assert(status==Enum.CreateContentResult.Success and content.SourceType==Enum.ContentSourceType.Opaque,tostring(status))
	table.remove(resources):Destroy()
	local part=Assets:CreateMeshPartAsync(content,{CollisionFidelity=Enum.CollisionFidelity.Box,RenderFidelity=Enum.RenderFidelity[fidelity]})
	local model=Instance.new("Model")
	table.insert(resources,model)
	model.Name=folder.Name
	part.Parent=model
	part.Anchored,part.CanCollide,part.CanTouch,part.CanQuery=true,false,false,false
	part.DoubleSided=true
	part.Color=Color3.new(1,1,1)
	assert(part.RenderFidelity.Name==fidelity and part.MeshContent.SourceType==Enum.ContentSourceType.Opaque)
	local maps={}
	for i,key in {"ColorMap","NormalMap","RoughnessMap","MetalnessMap"} do
		local w,h=buffer.readu32(data,i*8),buffer.readu32(data,i*8+4)
		local size=Vector2.new(w,h)
		local image=assert(Assets:CreateEditableImage({Size=size}))
		table.insert(resources,image)
		local pixels=buffer.create(w*h*4)
		buffer.copy(pixels,0,data,p,w*h*4)
		image:WritePixelsBuffer(Vector2.zero,size,pixels)
		maps[key]=Content.fromObject(image)
		p+=w*h*4
	end
	assert(p==buffer.len(data))
	local surface=Assets:CreateSurfaceAppearanceAsync(maps)
	surface.Parent=part
	return model
end
