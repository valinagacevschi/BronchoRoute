// Draw the exact package version on each native Mac icon size, without
// changing the source artwork or relying on fonts on the recipient's Mac.
#import <AppKit/AppKit.h>

static BOOL badge(NSURL *file, NSString *version) {
    NSBitmapImageRep *base = [[NSBitmapImageRep alloc] initWithData:[NSData dataWithContentsOfURL:file]];
    NSBitmapImageRep *bitmap = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
        pixelsWide:base.pixelsWide pixelsHigh:base.pixelsHigh bitsPerSample:8 samplesPerPixel:4
        hasAlpha:YES isPlanar:NO colorSpaceName:NSCalibratedRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
    if (!bitmap || bitmap.pixelsHigh != bitmap.pixelsWide) return NO;
    CGFloat size = bitmap.pixelsWide;
    bitmap.size = NSMakeSize(size, size);
    NSGraphicsContext *context = [NSGraphicsContext graphicsContextWithBitmapImageRep:bitmap];
    if (!context) return NO;
    [NSGraphicsContext saveGraphicsState];
    [NSGraphicsContext setCurrentContext:context];
    [base drawInRect:NSMakeRect(0, 0, size, size)];
    BOOL small = size <= 64;
    CGFloat height = round(size * (small ? .27 : .208));
    CGFloat width = round(size * (small ? .85 : .67));
    NSRect box = NSMakeRect(round((size-width)/2), round(size*.026), width, height);
    CGFloat radius = height * .31;
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:box xRadius:radius yRadius:radius];
    NSColor *ink = [NSColor colorWithSRGBRed:.045 green:.095 blue:.12 alpha:1];
    [[NSColor colorWithSRGBRed:1 green:.62 blue:.38 alpha:1] setFill];
    [path fill];
    if (size >= 32) {
        [ink setStroke];
        path.lineWidth = MAX(1, size*.012);
        [path stroke];
    }
    CGFloat points = height * .83;
    NSFont *font = [NSFont monospacedDigitSystemFontOfSize:points weight:NSFontWeightHeavy];
    NSDictionary *style = @{NSFontAttributeName:font, NSForegroundColorAttributeName:ink};
    CGFloat ratio = MIN(1, width * .87 / [version sizeWithAttributes:style].width);
    font = [NSFont monospacedDigitSystemFontOfSize:points*ratio weight:NSFontWeightHeavy];
    style = @{NSFontAttributeName:font, NSForegroundColorAttributeName:ink};
    NSSize text = [version sizeWithAttributes:style];
    [version drawAtPoint:NSMakePoint(NSMidX(box)-text.width/2, NSMidY(box)-text.height/2)
          withAttributes:style];
    [NSGraphicsContext restoreGraphicsState];
    NSData *png = [bitmap representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
    return [png writeToURL:file atomically:YES];
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 3) return 1;
        NSString *version = [NSString stringWithUTF8String:argv[1]];
        NSURL *folder = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[2]] isDirectory:YES];
        NSArray *files = [[NSFileManager defaultManager] contentsOfDirectoryAtURL:folder
            includingPropertiesForKeys:nil options:0 error:nil];
        int count = 0;
        for (NSURL *file in files) {
            if (![file.pathExtension isEqualToString:@"png"]) continue;
            if (!badge(file, version)) { NSLog(@"Could not badge %@", file); return 1; }
            count++;
        }
        if (count != 10) NSLog(@"Expected 10 icon PNGs, got %d", count);
        return count == 10 ? 0 : 1;
    }
}
