"""Select HIP even when Blender loads factory preferences."""
import bpy


def configure(scene):
    prefs = bpy.context.preferences.addons['cycles'].preferences
    try:
        prefs.compute_device_type = 'HIP'
    except TypeError:
        print('Cycles: HIP unsupported, using CPU')
        scene.cycles.device = 'CPU'
        return
    devices = prefs.get_devices_for_type('HIP')
    for device in devices:
        device.use = device.type == 'HIP'
    names = [device.name for device in devices if device.use]
    scene.cycles.device = 'GPU' if names else 'CPU'
    print('Cycles: HIP ' + ', '.join(names) if names else 'Cycles: no HIP GPU, using CPU')
