// Extra equivalence checks for the #011 webserv conditions (compiled with the
// upstream GoogleTest unit tests in the isolated build).
#include "../include/HttpRequest/HttpRequest.hpp"
#include "../include/HttpResponse/HttpResponse.hpp"
#include "../include/HttpResponse/StringBodySource.hpp"
#include <gtest/gtest.h>
#include <string>

class OneShotReader : public IReader {
public:
    explicit OneShotReader(const std::string& data) : data_(data), pos_(0) {}

    int read(char buffer[], int len) {
        if (pos_ >= data_.size()) return 0;
        int n = 0;
        while (n < len && pos_ < data_.size()) {
            buffer[n++] = data_[pos_++];
        }
        return n;
    }

private:
    std::string data_;
    size_t pos_;
};

TEST(Equiv011, RequestLineAndHeadersParse) {
    OneShotReader reader(
        "GET /hello HTTP/1.1\r\nHost: localhost\r\nX-Test: yes\r\n\r\n");
    HttpRequest request;
    while (!request.isDone()) request.parseFromReader(reader);
    EXPECT_EQ(request.getRequestLine().getMethod(), "GET");
    EXPECT_EQ(request.getRequestLine().getRequestTarget(), "/hello");
    EXPECT_EQ(request.getRequestLine().getHttpVersion(), "1.1");
    EXPECT_EQ(request.getFieldLines().get("host"), "localhost");
    EXPECT_EQ(request.getFieldLines().get("x-test"), "yes");
}

TEST(Equiv011, SetBodyRoundTrip) {
    HttpRequest request;
    request.setBody("payload");
    EXPECT_EQ(request.getBody().format(), "payload");
}

TEST(Equiv011, ResponseStreamsBodyChunks) {
    HttpResponse response;
    response.setBodySource(new StringBodySource("hello"));
    EXPECT_TRUE(response.bodyHasMore());
    EXPECT_EQ(response.nextBodyChunk(), "hello");
    EXPECT_FALSE(response.bodyHasMore());
}
