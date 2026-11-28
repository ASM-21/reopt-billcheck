# Run REopt.jl business-as-usual (no technologies) on every case in a manifest and
# write the year-one tariff outputs. Usage:
#   julia --project=<env with REopt, HiGHS, JuMP, JSON> run_cases.jl cases/manifest.json results.json
#
# Each case gives a URDB rate file, a load file (JSON array of kW), the load year and
# time steps per hour. No technologies are allowed, so grid purchases equal the load
# and REopt's year-one bill is purely its reading of the tariff.
using REopt, JuMP, HiGHS, JSON, Logging

manifest_path, out_path = ARGS[1], ARGS[2]
root = dirname(abspath(manifest_path))
cases = JSON.parsefile(manifest_path)
# Resume: keep results already written for this manifest.
results = isfile(out_path) ? JSON.parsefile(out_path) : Dict{String,Any}()

function run_case(c)
    rate = JSON.parsefile(joinpath(root, c["rate"]))
    rate = haskey(rate, "items") ? rate["items"][1] : rate
    loads = Float64.(JSON.parsefile(joinpath(root, c["load"])))
    d = Dict{String,Any}(
        "Site" => Dict("latitude" => 39.29, "longitude" => -76.61),
        "ElectricLoad" => Dict("loads_kw" => loads, "year" => c["year"]),
        "ElectricTariff" => Dict("urdb_response" => rate),
        "Settings" => Dict("time_steps_per_hour" => get(c, "time_steps_per_hour", 1)),
        "Financial" => get(c, "financial", Dict{String,Any}()),
    )
    p = REoptInputs(Scenario(d))
    # Tiered rates make the model a MILP with REopt's 1e10 big-M tier limits. A 1e-6
    # relative gap is well under a cent on these bills; the time limit keeps one hard
    # case from holding up the batch, and its status is reported if it binds.
    m = Model(optimizer_with_attributes(HiGHS.Optimizer, "output_flag" => false,
                                        "log_to_console" => false, "mip_rel_gap" => 1e-6,
                                        "time_limit" => 300.0))
    r = run_reopt(m, p)
    et = get(r, "ElectricTariff", Dict())
    keep = Dict{String,Any}(k => v for (k, v) in et if startswith(k, "year_one") || startswith(k, "monthly"))
    keep["status"] = get(r, "status", "?")
    keep["solve_seconds"] = get(r, "solver_seconds", missing) === missing ? nothing : r["solver_seconds"]
    keep["pwf_e"] = p.pwf_e
    keep["n_energy_tiers"] = p.s.electric_tariff.n_energy_tiers
    keep["energy_tier_limits"] = p.s.electric_tariff.energy_tier_limits
    return keep
end

for c in cases
    haskey(results, c["id"]) && continue
    t0 = time()
    try
        results[c["id"]] = with_logger(SimpleLogger(stderr, Logging.Error)) do
            run_case(c)
        end
    catch e
        msg = e === nothing ? "threw nothing (REopt throw(@error/@warn) pattern)" : sprint(showerror, e)
        results[c["id"]] = Dict("status" => "exception", "error" => first(msg, 500))
    end
    println(rpad(c["id"], 48), " ", results[c["id"]]["status"], "  ", round(time() - t0, digits=1), " s")
    open(out_path, "w") do io
        JSON.print(io, results, 1)
    end
end
