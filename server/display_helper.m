// Lemon's phone-shaped display ("Match my phone's shape", server/display.py).
//
//   lemon-display WIDTH HEIGHT   make the Mac's screen that size until stdin closes
//   lemon-display check          exit 0 when this macOS still has the API; nothing is created
//
// A wide Mac is a thin band on an upright phone. This creates a virtual
// display in the phone's shape and makes the real monitor(s) mirror it, so
// the Mac's one desktop (menu bar, Dock, every window) takes that shape and
// VNC and the video stream both show it edge to edge. One line on stdout says
// how it went: "ok WIDTH HEIGHT" once the Mac's screen is that size, or
// "error WHY" (and the process ends, the Mac as it was).
//
// One size per process, on purpose. The API can resize a display in place,
// but on macOS 26 that was seen to be ignored about every other time; ending
// the process is the one way of removing a display that always works, and a
// new one is up in under half a second. So another size is another process.
//
// The display exists only while this process lives, and the process only
// lives while its parent does: it ends when stdin closes or the parent exits,
// however either happens. macOS then drops the display and goes back to the
// real monitor's own saved arrangement by itself, so a crashed Lemon cannot
// leave the Mac in a phone's shape. Nothing is written to the Mac's display
// settings (the mirroring is for this login session only).
//
// macOS puts off every display change while the screen sleeps: a display
// made then is not mirrored, and one removed then stays until the screen next
// wakes. So the screen is woken first and kept awake while this display is up.
// A monitor that wakes (or is plugged in) arrives a moment later as a new
// display: once a second the helper checks that everything still mirrors it.
//
// CGVirtualDisplay is a private CoreGraphics API (the one BetterDisplay and
// DeskPad use), so its interface is declared here and may change with macOS.

#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <IOKit/pwr_mgt/IOPMLib.h>

@interface CGVirtualDisplayMode : NSObject
- (instancetype)initWithWidth:(NSUInteger)width height:(NSUInteger)height refreshRate:(double)refreshRate;
@end

@interface CGVirtualDisplaySettings : NSObject
@property (nonatomic) unsigned int hiDPI;
@property (nonatomic, strong) NSArray<CGVirtualDisplayMode *> *modes;
@end

@interface CGVirtualDisplayDescriptor : NSObject
@property (nonatomic, strong) dispatch_queue_t queue;
@property (nonatomic, strong) NSString *name;
@property (nonatomic) unsigned int maxPixelsWide;
@property (nonatomic) unsigned int maxPixelsHigh;
@property (nonatomic) CGSize sizeInMillimeters;
@property (nonatomic) unsigned int productID;
@property (nonatomic) unsigned int vendorID;
@property (nonatomic) unsigned int serialNum;
@end

@interface CGVirtualDisplay : NSObject
- (instancetype)initWithDescriptor:(CGVirtualDisplayDescriptor *)descriptor;
- (BOOL)applySettings:(CGVirtualDisplaySettings *)settings;
@property (nonatomic, readonly) CGDirectDisplayID displayID;
@end

// The same limits as server/display.py, which only asks for sizes inside them
static const NSUInteger kMinSide = 320;
static const NSUInteger kMaxSide = 4096;
static const double kRefreshRate = 60.0;
// ~110 ppi, like a desktop monitor: only sets the density macOS reports
static const double kMillimetersPerPixel = 0.23;
// How macOS tells this display from any other ("LE", "MN")
static const uint32_t kVendorID = 0x4c45;
static const uint32_t kProductID = 0x4d4e;
enum { kMaxDisplays = 16 };
static const CFTimeInterval kPollSeconds = 0.05;
// WindowServer brings a display online, or takes one away, in well under a second
static const CFTimeInterval kSettleSeconds = 8.0;
// A waking monitor is swapped for a stand-in display and back, about two seconds
// apart (seen on a Mac mini with a 4K monitor): the screen has settled once the
// list of displays has stayed the same for this long
static const CFTimeInterval kWakeQuietSeconds = 2.5;
static const CFTimeInterval kWakeSeconds = 12.0;
static const CFTimeInterval kKeepMirroredSeconds = 1.0;
static const int kExitFailed = 1;
static const int kExitUsage = 64;

// Wait on the main run loop, which is where this process hears of display changes
static BOOL waitUntil(BOOL (^isTrue)(void)) {
    const CFAbsoluteTime deadline = CFAbsoluteTimeGetCurrent() + kSettleSeconds;
    while (!isTrue()) {
        if (CFAbsoluteTimeGetCurrent() > deadline) {
            return NO;
        }
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, kPollSeconds, false);
    }
    return YES;
}

static BOOL hasApi(void) {
    return NSClassFromString(@"CGVirtualDisplay") && NSClassFromString(@"CGVirtualDisplayDescriptor")
        && NSClassFromString(@"CGVirtualDisplaySettings") && NSClassFromString(@"CGVirtualDisplayMode");
}

static uint32_t onlineDisplays(CGDirectDisplayID *displays) {
    uint32_t count = 0;
    return CGGetOnlineDisplayList(kMaxDisplays, displays, &count) == kCGErrorSuccess ? count : 0;
}

// Which displays there are and whether any sleeps, as one comparable value.
static NSString *screenState(BOOL *isAsleep) {
    CGDirectDisplayID displays[kMaxDisplays];
    const uint32_t count = onlineDisplays(displays);
    NSMutableString *state = [NSMutableString string];
    *isAsleep = NO;
    for (uint32_t i = 0; i < count; i++) {
        [state appendFormat:@"%u ", displays[i]];
        *isAsleep = *isAsleep || CGDisplayIsAsleep(displays[i]);
    }
    return state;
}

static void declareActivity(void) {
    IOPMAssertionID activity = kIOPMNullAssertionID;
    IOPMAssertionDeclareUserActivity(CFSTR("Lemon is changing the display"), kIOPMUserActiveLocal, &activity);
}

// Wake the screen as a key press would, keep it awake for as long as this
// process lives, and if it was asleep wait for its displays to settle.
static void wakeScreen(void) {
    BOOL isAsleep = NO;
    NSString *state = screenState(&isAsleep);
    declareActivity();
    IOPMAssertionID awake = kIOPMNullAssertionID;
    IOPMAssertionCreateWithName(kIOPMAssertPreventUserIdleDisplaySleep, kIOPMAssertionLevelOn, CFSTR("Lemon is showing the Mac in the phone's shape"), &awake);
    if (!isAsleep) {
        return;
    }
    // A screen that will not wake is no reason to stop: the change is tried anyway
    const CFAbsoluteTime deadline = CFAbsoluteTimeGetCurrent() + kWakeSeconds;
    CFAbsoluteTime quietSince = CFAbsoluteTimeGetCurrent();
    while (CFAbsoluteTimeGetCurrent() < deadline && (isAsleep || CFAbsoluteTimeGetCurrent() - quietSince < kWakeQuietSeconds)) {
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, kPollSeconds, false);
        NSString *found = screenState(&isAsleep);
        if (![found isEqualToString:state]) {
            state = found;
            quietSince = CFAbsoluteTimeGetCurrent();
        }
    }
}

// Is a display of ours still around: the one before this (another size), or one
// macOS has not got round to removing? Two of them cannot be told apart, and the new one never comes up.
static BOOL isEarlierDisplayGone(void) {
    CGDirectDisplayID displays[kMaxDisplays];
    const uint32_t count = onlineDisplays(displays);
    for (uint32_t i = 0; i < count; i++) {
        if (CGDisplayVendorNumber(displays[i]) == kVendorID && CGDisplayModelNumber(displays[i]) == kProductID) {
            return NO;
        }
    }
    return YES;
}

static BOOL isScreen(CGDirectDisplayID virtualID) {
    CGDirectDisplayID displays[kMaxDisplays];
    const uint32_t count = onlineDisplays(displays);
    for (uint32_t i = 0; i < count; i++) {
        if (displays[i] != virtualID && CGDisplayMirrorsDisplay(displays[i]) != virtualID) {
            return NO;
        }
    }
    return CGMainDisplayID() == virtualID;
}

// Make every real display mirror the virtual one, so it becomes the Mac's screen.
static BOOL mirrorOntoVirtual(CGDirectDisplayID virtualID) {
    CGDirectDisplayID displays[kMaxDisplays];
    const uint32_t count = onlineDisplays(displays);
    CGDisplayConfigRef config;
    if (CGBeginDisplayConfiguration(&config) != kCGErrorSuccess) {
        return NO;
    }
    CGConfigureDisplayOrigin(config, virtualID, 0, 0);
    for (uint32_t i = 0; i < count; i++) {
        if (displays[i] != virtualID) {
            CGConfigureDisplayMirrorOfDisplay(config, displays[i], virtualID);
        }
    }
    // Session only: nothing is written to the Mac's saved display settings.
    // Its own verdict is not trusted either way: what counts is what the Mac shows after
    CGCompleteDisplayConfiguration(config, kCGConfigureForSession);
    return waitUntil(^{ return isScreen(virtualID); });
}

// The display, once it is the Mac's screen at this size; else nil and why.
static CGVirtualDisplay *createDisplay(NSUInteger width, NSUInteger height, const char **problem) {
    CGVirtualDisplayDescriptor *descriptor = [[CGVirtualDisplayDescriptor alloc] init];
    descriptor.queue = dispatch_get_main_queue();
    descriptor.name = @"Lemon";
    descriptor.maxPixelsWide = (unsigned int)width;
    descriptor.maxPixelsHigh = (unsigned int)height;
    descriptor.sizeInMillimeters = CGSizeMake(width * kMillimetersPerPixel, height * kMillimetersPerPixel);
    descriptor.vendorID = kVendorID;
    descriptor.productID = kProductID;
    descriptor.serialNum = 1;
    CGVirtualDisplay *display = [[CGVirtualDisplay alloc] initWithDescriptor:descriptor];
    if (!display) {
        *problem = "macOS refused to create the display";
        return nil;
    }
    CGVirtualDisplaySettings *settings = [[CGVirtualDisplaySettings alloc] init];
    // One Mac pixel per point: the phone shows the picture at about half size
    // already, and a doubled one would be four times the video for no gain
    settings.hiDPI = 0;
    settings.modes = @[[[CGVirtualDisplayMode alloc] initWithWidth:width height:height refreshRate:kRefreshRate]];
    const CGDirectDisplayID displayID = display.displayID;
    if (![display applySettings:settings]) {
        *problem = "macOS refused that size";
    } else if (!waitUntil(^{ return (BOOL)(CGDisplayIsOnline(displayID) && CGDisplayPixelsWide(displayID) == width && CGDisplayPixelsHigh(displayID) == height); })) {
        *problem = "the display did not come up at that size";
    } else if (!mirrorOntoVirtual(displayID)) {
        *problem = "the display did not become the Mac's screen";
    } else {
        return display;
    }
    return nil;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc == 2 && strcmp(argv[1], "check") == 0) {
            return hasApi() ? 0 : kExitFailed;
        }
        const NSUInteger width = argc == 3 ? (NSUInteger)atoi(argv[1]) : 0;
        const NSUInteger height = argc == 3 ? (NSUInteger)atoi(argv[2]) : 0;
        if (width < kMinSide || height < kMinSide || width > kMaxSide || height > kMaxSide) {
            fprintf(stderr, "usage: lemon-display WIDTH HEIGHT | check   (each side %lu to %lu)\n", (unsigned long)kMinSide, (unsigned long)kMaxSide);
            return kExitUsage;
        }
        setvbuf(stdout, NULL, _IOLBF, 0);
        if (!hasApi()) {
            printf("error this macOS has no virtual display API\n");
            return kExitFailed;
        }
        // Go when the parent goes, even if it was killed and something else still
        // holds the other end of stdin (asked for before the check, so no exit is
        // missed). The screen is nudged first: macOS only takes the display away
        // while the screen is awake, and this process was what kept it so
        const pid_t parent = getppid();
        dispatch_source_t parentWatch = dispatch_source_create(DISPATCH_SOURCE_TYPE_PROC, (uintptr_t)parent, DISPATCH_PROC_EXIT, dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
        dispatch_source_set_event_handler(parentWatch, ^{
            declareActivity();
            _exit(0);
        });
        dispatch_resume(parentWatch);
        if (getppid() != parent) {
            return 0;
        }
        // And when stdin closes: how the parent says "back to normal". Nothing is ever
        // sent, so anything read is the end too
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            char byte;
            while (read(STDIN_FILENO, &byte, 1) < 0 && errno == EINTR) {
            }
            declareActivity();
            _exit(0);
        });

        wakeScreen();
        waitUntil(^{ return isEarlierDisplayGone(); });
        const char *problem = NULL;
        CGVirtualDisplay *display = createDisplay(width, height, &problem);
        if (!display) {
            printf("error %s\n", problem);
            return kExitFailed;
        }
        printf("ok %lu %lu\n", (unsigned long)width, (unsigned long)height);

        const CGDirectDisplayID displayID = display.displayID;
        dispatch_source_t keepMirrored = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, dispatch_get_main_queue());
        dispatch_source_set_timer(keepMirrored, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(kKeepMirroredSeconds * NSEC_PER_SEC)), (uint64_t)(kKeepMirroredSeconds * NSEC_PER_SEC), NSEC_PER_SEC / 10);
        dispatch_source_set_event_handler(keepMirrored, ^{
            if (!isScreen(displayID)) {
                mirrorOntoVirtual(displayID);
            }
        });
        dispatch_resume(keepMirrored);
        // The display lives as long as this does: until one of the two watchers above ends the process
        CFRunLoopRun();
    }
    return 0;
}
