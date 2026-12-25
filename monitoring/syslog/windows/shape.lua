-- shape.lua: Fluent Bit filter on DC01 and DC02. Decision 027.
-- Turns a Windows event into one syslog line that rsyslog on mon01 writes as
-- one line, and that Zabbix log items can match on "EventID=4740" and so on.

-- Windows Level -> syslog severity: 1 Critical -> 2 crit, 2 Error -> 3 err,
-- 3 Warning -> 4 warning. Everything else, audit events included, -> 5 notice.
local SEVERITY = { [1] = "2", [2] = "3", [3] = "4" }

function shape(tag, timestamp, record)
    local msg = record["Message"] or ""
    msg = string.gsub(msg, "[\r\n\t]+", " ")
    msg = string.gsub(msg, "%s%s+", " ")

    record["Message"] = string.format("EventID=%s Provider=%s Channel=%s %s",
        tostring(record["EventID"]), tostring(record["ProviderName"]),
        tostring(record["Channel"]), msg)

    -- RFC 5424 APP-NAME can't contain spaces ("Directory Service").
    local app = string.gsub(record["Channel"] or "Windows", "[^%w%-]", "")
    record["app"] = app

    record["sev"] = SEVERITY[tonumber(record["Level"])] or "5"
    return 1, timestamp, record
end
