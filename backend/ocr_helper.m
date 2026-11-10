// Gravity AI screen reader.
//
// Uses Apple's Vision framework to recognise text in a screenshot and prints
// JSON with normalised bounding boxes. The Python wrapper converts those boxes
// into macOS screen points so Gravity can click what it read.

#import <Foundation/Foundation.h>
#import <AppKit/AppKit.h>
#import <Vision/Vision.h>
#import <ImageIO/ImageIO.h>

static void emit(NSDictionary *payload) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:payload options:0 error:nil];
    NSString *text = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
    printf("%s\n", text.UTF8String);
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc < 2) {
            emit(@{@"status": @"error", @"message": @"usage: ocr_helper <image-path> [language]"});
            return 1;
        }
        NSString *path = [NSString stringWithUTF8String:argv[1]];
        NSString *language = argc >= 3 ? [NSString stringWithUTF8String:argv[2]] : @"en-US";
        NSURL *url = [NSURL fileURLWithPath:path];
        CGImageSourceRef source = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
        if (!source) {
            emit(@{@"status": @"error", @"message": @"Could not open the screenshot."});
            return 1;
        }
        CGImageRef image = CGImageSourceCreateImageAtIndex(source, 0, NULL);
        CFRelease(source);
        if (!image) {
            emit(@{@"status": @"error", @"message": @"Could not decode the screenshot."});
            return 1;
        }

        VNImageRequestHandler *handler =
            [[VNImageRequestHandler alloc] initWithCGImage:image options:@{}];
        VNRecognizeTextRequest *request = [[VNRecognizeTextRequest alloc] init];
        request.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        request.usesLanguageCorrection = YES;
        if (@available(macOS 11.0, *)) {
            request.recognitionLanguages = @[language];
        }

        NSError *error = nil;
        BOOL ok = [handler performRequests:@[request] error:&error];
        if (!ok || error) {
            emit(@{@"status": @"error",
                   @"message": error.localizedDescription ?: @"Vision could not read the image."});
            CGImageRelease(image);
            return 1;
        }

        NSMutableArray *lines = [NSMutableArray array];
        for (VNRecognizedTextObservation *observation in request.results) {
            VNRecognizedText *candidate = [[observation topCandidates:1] firstObject];
            if (!candidate || candidate.string.length == 0) continue;
            CGRect box = observation.boundingBox;
            [lines addObject:@{
                @"text": candidate.string,
                @"confidence": @(candidate.confidence),
                @"x": @(box.origin.x),
                @"y": @(box.origin.y),
                @"w": @(box.size.width),
                @"h": @(box.size.height),
            }];
        }

        emit(@{
            @"status": @"success",
            @"width": @(CGImageGetWidth(image)),
            @"height": @(CGImageGetHeight(image)),
            @"lines": lines,
        });
        CGImageRelease(image);
    }
    return 0;
}
