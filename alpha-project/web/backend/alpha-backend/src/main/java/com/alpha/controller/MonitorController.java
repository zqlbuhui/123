package com.alpha.controller;

import com.alpha.service.MonitorService;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 系统监控 API
 */
@RestController
@RequestMapping("/api")
public class MonitorController {

    private final MonitorService service;

    public MonitorController(MonitorService service) {
        this.service = service;
    }

    @GetMapping("/blacklist")
    public List<Map<String, Object>> blacklist() {
        return service.getBlacklist();
    }

    @GetMapping("/sim-cache-stats")
    public Map<String, Object> simCacheStats() {
        return service.getSimCacheStats();
    }

    @GetMapping("/checkpoint")
    public Map<String, Object> checkpoint() {
        return service.getCheckpoint();
    }

    @GetMapping("/fields-cache-stats")
    public Map<String, Object> fieldsCacheStats() {
        return service.getFieldsCacheStats();
    }

    @GetMapping("/funnel-data")
    public Map<String, Object> funnelData() {
        return service.getFunnelData();
    }

    @GetMapping("/pending-oos")
    public Object pendingOos() {
        return service.getPendingOos();
    }

    @GetMapping("/sim-cache")
    public List<Map<String, Object>> simCache() {
        return service.getSimCache();
    }
}
