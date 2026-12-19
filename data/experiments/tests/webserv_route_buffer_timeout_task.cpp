// Grader for task webserv_route_buffer_timeout (#011).
#include "../include/Config.hpp"
#include "../include/Handlers/ErrorRenderer.hpp"
#include "../include/Handlers/HandlerFactory.hpp"
#include "../include/HttpRequest/HttpRequest.hpp"
#include "../include/HttpResponse/HttpResponse.hpp"
#include "../include/Settings.hpp"
#include <gtest/gtest.h>
#include <string>
#include <utility>
#include <vector>

TEST(Task011Route, TimeoutIsThirtySeconds) {
    EXPECT_EQ(Settings::TIMEOUT_REQUEST_MS, 30000ul);
}

TEST(Task011Route, LocationMatchingRespectsPathBoundary) {
    std::vector<Location::AllowedMethods> methods;
    methods.push_back(Location::GET);
    std::vector<Location> locations;
    locations.push_back(Location("/upload", methods, "302", "/", "", "", false));
    locations.push_back(Location("/upload2", methods, "301", "/", "", "", false));
    std::vector<std::pair<Location::StatusCodes, std::string> > error_pages;
    VirtualHost vh("127.0.0.1", "12345", 1024, error_pages, locations);
    ErrorRenderer renderer(error_pages);

    HttpRequest req2;
    req2.setRequestLine("GET", "/upload2/file", "1.1");
    IRequestHandler* h2 = createHandler(req2, vh, renderer);
    HttpResponse* r2 = h2->handle(req2);
    EXPECT_NE(r2->getBytesHeader().find("301"), std::string::npos);
    delete r2;
    delete h2;

    HttpRequest req1;
    req1.setRequestLine("GET", "/upload/file", "1.1");
    IRequestHandler* h1 = createHandler(req1, vh, renderer);
    HttpResponse* r1 = h1->handle(req1);
    EXPECT_NE(r1->getBytesHeader().find("302"), std::string::npos);
    delete r1;
    delete h1;
}
