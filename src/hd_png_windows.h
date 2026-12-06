#pragma once

#include <SDL3/SDL.h>
#include <windows.h>
#include <wincodec.h>
#include <filesystem>

namespace sm3dl {
namespace hd_png_detail {

template<class T> struct ComPtr {
    T *value = nullptr;
    ~ComPtr() { if (value) value->Release(); }
};

struct Apartment {
    HRESULT result = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    ~Apartment() { if (SUCCEEDED(result)) CoUninitialize(); }
};

} // namespace hd_png_detail

// Returns an SDL-owned, straight-alpha RGBA surface, like the SDL PNG path.
// Leave COM, codec, format and allocation failures to the caller's SDL fallback.
inline SDL_Surface *load_windows_png(const std::filesystem::path &path) {
    const hd_png_detail::Apartment apartment;
    if (FAILED(apartment.result) && apartment.result != RPC_E_CHANGED_MODE) return nullptr;
    hd_png_detail::ComPtr<IWICImagingFactory> factory;
    hd_png_detail::ComPtr<IWICBitmapDecoder> decoder;
    hd_png_detail::ComPtr<IWICBitmapFrameDecode> frame;
    hd_png_detail::ComPtr<IWICFormatConverter> convert;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
                IID_IWICImagingFactory, reinterpret_cast<void **>(&factory.value))) ||
        FAILED(factory.value->CreateDecoderFromFilename(path.c_str(), &GUID_VendorMicrosoft, GENERIC_READ,
                WICDecodeMetadataCacheOnDemand, &decoder.value)) ||
        FAILED(decoder.value->GetFrame(0, &frame.value))) return nullptr;

    GUID format{};
    UINT w = 0, h = 0;
    if (FAILED(decoder.value->GetContainerFormat(&format)) || format != GUID_ContainerFormatPng ||
        FAILED(frame.value->GetSize(&w, &h)) || !w || !h || w > 8192 || h > 8192 ||
        FAILED(factory.value->CreateFormatConverter(&convert.value)) ||
        FAILED(convert.value->Initialize(frame.value, GUID_WICPixelFormat32bppRGBA, WICBitmapDitherTypeNone,
                nullptr, 0.0, WICBitmapPaletteTypeCustom))) return nullptr;

    auto *surface = SDL_CreateSurface(int(w), int(h), SDL_PIXELFORMAT_RGBA32);
    if (!surface) return nullptr;
    if (FAILED(convert.value->CopyPixels(nullptr, surface->pitch, surface->pitch * h,
                static_cast<BYTE *>(surface->pixels)))) {
        SDL_DestroySurface(surface);
        return nullptr;
    }
    return surface;
}

} // namespace sm3dl
