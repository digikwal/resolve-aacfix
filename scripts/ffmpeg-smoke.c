/* Encode and decode silence through the shipped AAC implementation. */
#include <stdio.h>
#include <libavcodec/avcodec.h>
#include <libavutil/samplefmt.h>

static int drain(AVCodecContext *encoder, AVCodecContext *decoder,
                 AVPacket *packet, AVFrame *output, int *frames)
{
    int ret;
    while ((ret = avcodec_receive_packet(encoder, packet)) >= 0) {
        int sent = avcodec_send_packet(decoder, packet);
        av_packet_unref(packet);
        if (sent < 0)
            return sent;
        while ((sent = avcodec_receive_frame(decoder, output)) >= 0) {
            if (output->sample_rate != 48000 || output->ch_layout.nb_channels != 2 ||
                output->nb_samples <= 0)
                return AVERROR_INVALIDDATA;
            (*frames)++;
            av_frame_unref(output);
        }
        if (sent != AVERROR(EAGAIN) && sent != AVERROR_EOF)
            return sent;
    }
    return (ret == AVERROR(EAGAIN) || ret == AVERROR_EOF) ? 0 : ret;
}

int main(void)
{
    AVCodecContext *encoder = avcodec_alloc_context3(avcodec_find_encoder(AV_CODEC_ID_AAC));
    AVCodecContext *decoder = avcodec_alloc_context3(avcodec_find_decoder(AV_CODEC_ID_AAC));
    AVCodecParameters *parameters = avcodec_parameters_alloc();
    AVFrame *input = av_frame_alloc(), *output = av_frame_alloc();
    AVPacket *packet = av_packet_alloc();
    int result = 1, frames = 0;
    if (!encoder || !decoder || !parameters || !input || !output || !packet)
        goto cleanup;
    encoder->sample_rate = 48000;
    encoder->sample_fmt = AV_SAMPLE_FMT_FLTP;
    encoder->bit_rate = 64000;
    encoder->time_base = (AVRational){1, 48000};
    av_channel_layout_default(&encoder->ch_layout, 2);
    if (avcodec_open2(encoder, NULL, NULL) < 0 ||
        avcodec_parameters_from_context(parameters, encoder) < 0 ||
        avcodec_parameters_to_context(decoder, parameters) < 0 ||
        avcodec_open2(decoder, NULL, NULL) < 0)
        goto cleanup;
    input->format = encoder->sample_fmt;
    input->sample_rate = encoder->sample_rate;
    input->nb_samples = encoder->frame_size;
    if (av_channel_layout_copy(&input->ch_layout, &encoder->ch_layout) < 0 ||
        av_frame_get_buffer(input, 0) < 0)
        goto cleanup;
    for (int i = 0; i < 4; i++) {
        if (av_frame_make_writable(input) < 0 ||
            av_samples_set_silence(input->extended_data, 0, input->nb_samples, 2,
                                  encoder->sample_fmt) < 0)
            goto cleanup;
        input->pts = (int64_t)i * input->nb_samples;
        if (avcodec_send_frame(encoder, input) < 0 ||
            drain(encoder, decoder, packet, output, &frames) < 0)
            goto cleanup;
    }
    if (avcodec_send_frame(encoder, NULL) < 0 ||
        drain(encoder, decoder, packet, output, &frames) < 0 || frames == 0)
        goto cleanup;
    printf("AAC encode/decode passed: %d frames, 48000 Hz, stereo\n", frames);
    result = 0;
cleanup:
    av_packet_free(&packet);
    av_frame_free(&input);
    av_frame_free(&output);
    avcodec_parameters_free(&parameters);
    avcodec_free_context(&encoder);
    avcodec_free_context(&decoder);
    if (result)
        fprintf(stderr, "AAC functional decode test failed\n");
    return result;
}
