"""
The Mac's displays as macOS has them, and what that means for the phone: which
display it looks at, and the framebuffer a pointer position is exact in.

The app must never assume that its Screen Sharing session and its picture
are of the screen the Mac has now. A session keeps the framebuffer it was
opened with: when the Mac's screen changes under it ("Match my phone's
shape", a monitor plugged in or woken, another resolution) every position
sent through it lands somewhere else, and its picture is of the old screen.
That is what "the pointer is offset" was on a Mac with a monitor mirroring
Lemon's display: a 3840 x 2160 session, opened a moment before the Mac
took a 1344 x 956 shape.

So the layout is read here (CoreGraphics through ctypes: no permission
needed, nothing is changed) and mapping() turns it into the one answer the
app checks itself against (GET /api/screen). mapping() is pure: the tests
feed it made-up layouts. cursor() is where the Mac's cursor really is, for
the checks that put it beside the phone's pointer (pointercheck.py,
tests/real_pointer.py): the only proof there is.

Seen on macOS 26 (a Mac mini, a 4K monitor at "looks like 1920 x 1080"):
a capture started while the monitor mirrors Lemon's display is that display,
edge to edge; one started before stays on the monitor's own pixels. A
monitor that wakes or re-syncs is swapped for a stand-in display (vendor
"unkn", 1920 x 1080) for a few seconds and back, and for an instant there
is no main display at all.
"""
import ctypes
import ctypes.util
import json
import os

MAX_DISPLAYS = 16
# For the tests: a file holding the layout() to report, since the machines that run them
# have whatever screen they have, or none
GIVEN_LAYOUT = os.environ.get('LEMON_SCREEN_LAYOUT')
# How macOS tells Lemon's own display from any other ("LE", "MN": display_helper.m)
VIRTUAL_VENDOR_ID = 0x4c45
VIRTUAL_PRODUCT_ID = 0x4d4e


class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ('x', 'y', 'width', 'height')]


_graphics = None


def graphics():
    """CoreGraphics, loaded on first use: importing this module must work where there is no window server."""
    global _graphics
    if _graphics is None:
        library = ctypes.CDLL(ctypes.util.find_library('CoreGraphics'))
        library.CGDisplayBounds.restype = Rect
        library.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        library.CGDisplayCopyDisplayMode.restype = ctypes.c_void_p
        library.CGDisplayCopyDisplayMode.argtypes = [ctypes.c_uint32]
        library.CGDisplayModeRelease.argtypes = [ctypes.c_void_p]
        for name in ('CGDisplayModeGetPixelWidth', 'CGDisplayModeGetPixelHeight'):
            getattr(library, name).restype = ctypes.c_size_t
            getattr(library, name).argtypes = [ctypes.c_void_p]
        _graphics = library
    return _graphics


def backing_pixels(display_id):
    """The display's real pixels: twice its points on a HiDPI ("Retina") mode. CGDisplayPixelsWide gives points there."""
    library = graphics()
    mode = library.CGDisplayCopyDisplayMode(display_id)
    if not mode:
        return [library.CGDisplayPixelsWide(display_id), library.CGDisplayPixelsHigh(display_id)]
    try:
        return [library.CGDisplayModeGetPixelWidth(mode), library.CGDisplayModeGetPixelHeight(mode)]
    finally:
        library.CGDisplayModeRelease(mode)


def layout():
    """
    Every display that is online: {'main': id, 'displays': [{'id', 'bounds':
    [x, y, width, height] in points on the Mac's one desktop, 'pixels':
    [width, height] it really has, 'mirrors': the id it shows a copy of (0
    for none), 'virtual': is it Lemon's own}]}, in id order.
    """
    if GIVEN_LAYOUT:
        with open(GIVEN_LAYOUT) as f:
            return json.load(f)
    library = graphics()
    ids = (ctypes.c_uint32 * MAX_DISPLAYS)()
    count = ctypes.c_uint32(0)
    library.CGGetOnlineDisplayList(MAX_DISPLAYS, ids, ctypes.byref(count))
    displays = []
    for display_id in sorted(ids[:count.value]):
        bounds = library.CGDisplayBounds(display_id)
        displays.append({
            'id': display_id,
            'bounds': [bounds.x, bounds.y, bounds.width, bounds.height],
            'pixels': backing_pixels(display_id),
            'mirrors': library.CGDisplayMirrorsDisplay(display_id),
            'virtual': library.CGDisplayVendorNumber(display_id) == VIRTUAL_VENDOR_ID and library.CGDisplayModelNumber(display_id) == VIRTUAL_PRODUCT_ID,
        })
    return {'main': library.CGMainDisplayID(), 'displays': displays}


def mapping(found):
    """
    What the phone needs of a layout() to show the Mac and point at it:

      'displays'      the layout's own list
      'screen'        the display the phone looks at and points on, the main
                      one: {'display': id, 'bounds': [x, y, width, height] in
                      points, 'pixels': [width, height] of the picture of it}
      'framebuffer'   {'width', 'height'}: the size Screen Sharing's
                      framebuffer has when a pointer position in it lands on
                      the same spot of that display. A session that reports
                      another size was opened for an earlier arrangement and
                      points somewhere else: the app opens a new one. None
                      when the framebuffer is not that one display (several
                      side by side): then it is all of them, and the app
                      shows and points at the framebuffer itself.
    """
    displays = found['displays']
    main = next((display for display in displays if display['id'] == found['main']), None)
    if not main:
        return {'displays': displays, 'screen': None, 'framebuffer': None}
    # A display that shows a copy of another adds nothing to the desktop
    desktop = [display for display in displays if not display['mirrors']]
    is_alone = [display['id'] for display in desktop] == [main['id']]
    width, height = main['pixels']
    return {
        'displays': displays,
        'screen': {'display': main['id'], 'bounds': main['bounds'], 'pixels': [width, height]},
        'framebuffer': {'width': width, 'height': height} if is_alone else None,
    }


class Point(ctypes.Structure):
    _fields_ = [('x', ctypes.c_double), ('y', ctypes.c_double)]


def cursor():
    """Where the Mac's cursor really is, (x, y) in points on its desktop. Needs no permission."""
    library = graphics()
    library.CGEventCreate.restype = ctypes.c_void_p
    library.CGEventCreate.argtypes = [ctypes.c_void_p]
    library.CGEventGetLocation.restype = Point
    library.CGEventGetLocation.argtypes = [ctypes.c_void_p]
    core = ctypes.CDLL(ctypes.util.find_library('CoreFoundation'))
    core.CFRelease.argtypes = [ctypes.c_void_p]
    event = library.CGEventCreate(None)
    try:
        location = library.CGEventGetLocation(event)
        return location.x, location.y
    finally:
        core.CFRelease(event)
